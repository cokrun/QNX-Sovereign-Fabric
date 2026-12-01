# src/cognitive/open_variable_engine.py
"""
Zone 2-3 Open-Variable & SQLite WAL Adaptive Rule Engine.

Maintains a persistent, hot-reloadable SQLite 3 database (PRAGMA journal_mode=WAL)
exclusively inside Zone 2-3 (Cores 2-3) so Core 0 and Core 1 remain 100% free of
disk or database I/O.

Tables managed in sovereign_rules.db:
  - open_variables       : Unrestricted runtime variables (var_key, var_value, bounds, domain_tag)
  - adaptive_rules       : Hot-reloadable autonomous expressions with action_mode (ADD/MULTIPLY/CLAMP_MAX/SET)
  - adaptation_audit_log : Mutual negotiation verdicts (Observer -> Synthesizer -> Auditor -> Core 0 Gatekeeper)
"""

from __future__ import annotations

import ast
import errno
import json
import math
import operator
import re
import sqlite3
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

try:
    from .qnx_bridge import fail_loud
except ImportError:
    from qnx_bridge import fail_loud  # type: ignore[no-redef]


DEFAULT_QNX_DB_PATH = Path("/tmp/sovereign/sovereign_rules.db")
DEFAULT_SEED_PATH = Path(__file__).resolve().parent.parent.parent / "profiles" / "open_variables.json"

ALLOWED_TARGET_PARAMS = frozenset(
    {
        "kp",
        "ki",
        "kd",
        "w_thermal",
        "w_memory",
        "w_cpu",
        "w_latency",
        "blend_alpha",
        "poll_interval_ns",
        "poll_interval_ms",
    }
)

ALLOWED_ACTION_MODES = frozenset({"ADD", "MULTIPLY", "CLAMP_MAX", "SET"})

_SAFE_BIN_OPS: Dict[type, Callable[[float, float], float]] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: lambda a, b: (a / b) if abs(b) > 1e-12 else 0.0,
}

_SAFE_CMP_OPS: Dict[type, Callable[[float, float], bool]] = {
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
}

_BOOL_KW_RE = re.compile(r"\b(AND|OR|NOT)\b", flags=re.IGNORECASE)


def _normalize_expr(expr: str) -> str:
    """Normalize uppercase SQL-style AND/OR/NOT keywords to Python boolean operators."""
    return _BOOL_KW_RE.sub(lambda m: m.group(1).lower(), expr.strip())


@dataclass(frozen=True)
class OpenVariableRecord:
    var_key: str
    var_value: float
    var_type: str
    domain_tag: str
    min_bound: float
    max_bound: float
    description: str
    updated_at: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "var_key": self.var_key,
            "var_value": round(self.var_value, 6),
            "var_type": self.var_type,
            "domain_tag": self.domain_tag,
            "min_bound": self.min_bound,
            "max_bound": self.max_bound,
            "description": self.description,
            "updated_at": round(self.updated_at, 3),
        }


@dataclass(frozen=True)
class AdaptiveRuleRecord:
    rule_id: str
    rule_name: str
    condition_expr: str
    target_param: str
    action_mode: str
    adjustment_delta: float
    priority: int
    enabled: bool
    updated_at: float

    def to_dict(self) -> Dict[str, Any]:
        return {
            "rule_id": self.rule_id,
            "rule_name": self.rule_name,
            "condition_expr": self.condition_expr,
            "target_param": self.target_param,
            "action_mode": self.action_mode,
            "adjustment_delta": round(self.adjustment_delta, 6),
            "priority": self.priority,
            "enabled": self.enabled,
            "updated_at": round(self.updated_at, 3),
        }


@dataclass(frozen=True)
class RuleActionSpec:
    rule_id: str
    target_param: str
    action_mode: str
    value: float
    priority: int


@dataclass(frozen=True)
class RuleEvaluationResult:
    triggered_rule_ids: Tuple[str, ...]
    param_deltas: Dict[str, float]
    param_actions: Tuple[RuleActionSpec, ...]
    active_variable_count: int
    evaluated_rule_count: int
    reasoning_summary: str


def _eval_ast_node(node: ast.AST, env: Dict[str, float]) -> Any:
    if isinstance(node, ast.Expression):
        return _eval_ast_node(node.body, env)
    if isinstance(node, ast.Constant):
        if isinstance(node.value, (int, float, bool)):
            return float(node.value) if not isinstance(node.value, bool) else bool(node.value)
        raise ValueError(f"Unsupported constant type: {type(node.value).__name__}")
    if isinstance(node, ast.Name):
        key = node.id
        if key in env:
            return float(env[key])
        return 0.0
    if isinstance(node, ast.UnaryOp):
        val = _eval_ast_node(node.operand, env)
        if isinstance(node.op, ast.Not):
            return not bool(val)
        if isinstance(node.op, ast.USub):
            return -float(val)
        if isinstance(node.op, ast.UAdd):
            return +float(val)
        raise ValueError(f"Unsupported unary operator: {type(node.op).__name__}")
    if isinstance(node, ast.BinOp):
        op_fn = _SAFE_BIN_OPS.get(type(node.op))
        if op_fn is None:
            raise ValueError(f"Unsupported binary operator: {type(node.op).__name__}")
        return op_fn(float(_eval_ast_node(node.left, env)), float(_eval_ast_node(node.right, env)))
    if isinstance(node, ast.BoolOp):
        if isinstance(node.op, ast.And):
            return all(bool(_eval_ast_node(v, env)) for v in node.values)
        if isinstance(node.op, ast.Or):
            return any(bool(_eval_ast_node(v, env)) for v in node.values)
        raise ValueError(f"Unsupported boolean operator: {type(node.op).__name__}")
    if isinstance(node, ast.Compare):
        left_val = float(_eval_ast_node(node.left, env))
        for op_node, comp_node in zip(node.ops, node.comparators):
            cmp_fn = _SAFE_CMP_OPS.get(type(op_node))
            if cmp_fn is None:
                raise ValueError(f"Unsupported comparison operator: {type(op_node).__name__}")
            right_val = float(_eval_ast_node(comp_node, env))
            if not cmp_fn(left_val, right_val):
                return False
            left_val = right_val
        return True
    raise ValueError(f"Unsupported AST expression node: {type(node).__name__}")


def evaluate_condition_expr(expr: str, env: Dict[str, float]) -> bool:
    """Safely evaluate a deterministic boolean rule expression without Python eval()."""
    cleaned = _normalize_expr(expr)
    if not cleaned:
        return False
    tree = ast.parse(cleaned, mode="eval")
    return bool(_eval_ast_node(tree, env))


def apply_rule_actions(base_params: Dict[str, float], rule_eval: Optional[RuleEvaluationResult]) -> Dict[str, float]:
    """Deterministically apply ADD, MULTIPLY, CLAMP_MAX, and SET rule actions in priority order."""
    out = dict(base_params)
    if rule_eval is None or not rule_eval.param_actions:
        return out
    for act in rule_eval.param_actions:
        p = act.target_param
        if p == "poll_interval_ms" and "poll_interval_ns" in out:
            cur_ms = out["poll_interval_ns"] / 1_000_000.0
            if act.action_mode == "ADD":
                cur_ms += act.value
            elif act.action_mode == "MULTIPLY":
                cur_ms *= act.value
            elif act.action_mode == "CLAMP_MAX":
                cur_ms = min(cur_ms, act.value)
            elif act.action_mode == "SET":
                cur_ms = act.value
            out["poll_interval_ns"] = cur_ms * 1_000_000.0
            continue
        if p not in out:
            continue
        cur = float(out[p])
        if act.action_mode == "ADD":
            out[p] = cur + act.value
        elif act.action_mode == "MULTIPLY":
            out[p] = cur * act.value
        elif act.action_mode == "CLAMP_MAX":
            out[p] = min(cur, act.value)
        elif act.action_mode == "SET":
            out[p] = act.value
    return out


class OpenVariableEngine:
    """
    Thread-safe SQLite WAL open-variable and autonomous regulatory rule engine for Zone 2-3.
    """

    def __init__(
        self,
        db_path: Path = DEFAULT_QNX_DB_PATH,
        seed_path: Optional[Path] = None,
    ) -> None:
        self._db_path = Path(db_path)
        self._seed_path = Path(seed_path) if seed_path is not None else DEFAULT_SEED_PATH
        self._lock = threading.RLock()
        self._conn: Optional[sqlite3.Connection] = None
        self._initialize_database()

    @property
    def db_path(self) -> Path:
        return self._db_path

    def _ensure_column(self, conn: sqlite3.Connection, table: str, col: str, ddl_type: str) -> None:
        cols = {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table})").fetchall()}
        if col not in cols:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {ddl_type}")

    def _initialize_database(self) -> None:
        with self._lock:
            try:
                self._db_path.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(
                    str(self._db_path),
                    timeout=5.0,
                    check_same_thread=False,
                )
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("PRAGMA synchronous=NORMAL;")
                conn.execute("PRAGMA busy_timeout=2500;")
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS open_variables (
                        var_key     TEXT PRIMARY KEY,
                        var_value   REAL NOT NULL,
                        var_type    TEXT NOT NULL DEFAULT 'float',
                        domain_tag  TEXT NOT NULL DEFAULT 'custom',
                        min_bound   REAL NOT NULL DEFAULT 0.0,
                        max_bound   REAL NOT NULL DEFAULT 1.0,
                        description TEXT NOT NULL DEFAULT '',
                        updated_at  REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS adaptive_rules (
                        rule_id          TEXT PRIMARY KEY,
                        rule_name        TEXT NOT NULL,
                        condition_expr   TEXT NOT NULL,
                        target_param     TEXT NOT NULL,
                        action_mode      TEXT NOT NULL DEFAULT 'ADD',
                        adjustment_delta REAL NOT NULL,
                        priority         INTEGER NOT NULL DEFAULT 50,
                        enabled          INTEGER NOT NULL DEFAULT 1,
                        updated_at       REAL NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS adaptation_audit_log (
                        id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                        timestamp_utc      REAL NOT NULL,
                        timestamp_ns       INTEGER NOT NULL DEFAULT 0,
                        proposal_id        INTEGER NOT NULL,
                        observer_regime    TEXT NOT NULL DEFAULT 'NOMINAL_STEADY',
                        active_rules_count INTEGER NOT NULL,
                        matched_rules      TEXT NOT NULL DEFAULT '',
                        proposed_kp        REAL NOT NULL,
                        approved_kp        REAL NOT NULL,
                        omega_global       REAL NOT NULL,
                        auditor_verdict    TEXT NOT NULL DEFAULT 'PASS',
                        gatekeeper_verdict TEXT NOT NULL DEFAULT 'APPROVED_BASELINE'
                    );
                    """
                )
                # Forward-compatible schema migrations for pre-existing databases
                self._ensure_column(conn, "adaptive_rules", "action_mode", "TEXT NOT NULL DEFAULT 'ADD'")
                audit_cols = {str(r[1]) for r in conn.execute("PRAGMA table_info(adaptation_audit_log)").fetchall()}
                if "semantic_context" in audit_cols:
                    conn.execute("DROP TABLE adaptation_audit_log")
                    conn.execute(
                        """
                        CREATE TABLE adaptation_audit_log (
                            id                 INTEGER PRIMARY KEY AUTOINCREMENT,
                            timestamp_utc      REAL NOT NULL,
                            timestamp_ns       INTEGER NOT NULL DEFAULT 0,
                            proposal_id        INTEGER NOT NULL,
                            observer_regime    TEXT NOT NULL DEFAULT 'NOMINAL_STEADY',
                            active_rules_count INTEGER NOT NULL,
                            matched_rules      TEXT NOT NULL DEFAULT '',
                            proposed_kp        REAL NOT NULL,
                            approved_kp        REAL NOT NULL,
                            omega_global       REAL NOT NULL,
                            auditor_verdict    TEXT NOT NULL DEFAULT 'PASS',
                            gatekeeper_verdict TEXT NOT NULL DEFAULT 'APPROVED_BASELINE'
                        );
                        """
                    )
                conn.commit()
                self._conn = conn
                self._seed_if_empty()
            except sqlite3.Error as exc:
                fail_loud(
                    "open_variable_engine",
                    "sqlite3.connect(WAL)",
                    errno.EIO,
                    f"Failed to initialize {self._db_path}: {exc}",
                )
                raise

    def _seed_if_empty(self) -> None:
        assert self._conn is not None
        var_count = int(self._conn.execute("SELECT COUNT(*) FROM open_variables").fetchone()[0])
        rule_count = int(self._conn.execute("SELECT COUNT(*) FROM adaptive_rules").fetchone()[0])
        if var_count > 0 and rule_count > 0:
            return
        if not self._seed_path.is_file():
            return

        seed_data = json.loads(self._seed_path.read_text(encoding="utf-8"))
        now_ts = time.time()

        if var_count == 0:
            for item in seed_data.get("open_variables", []):
                self.upsert_variable(
                    var_key=str(item["var_key"]),
                    var_value=float(item["var_value"]),
                    var_type=str(item.get("var_type", "float")),
                    domain_tag=str(item.get("domain_tag", "custom")),
                    min_bound=float(item.get("min_bound", 0.0)),
                    max_bound=float(item.get("max_bound", 1.0)),
                    description=str(item.get("description", "")),
                    updated_at=now_ts,
                )

        if rule_count == 0:
            for rule in seed_data.get("adaptive_rules", []):
                self.upsert_rule(
                    rule_id=str(rule["rule_id"]),
                    rule_name=str(rule["rule_name"]),
                    condition_expr=str(rule["condition_expr"]),
                    target_param=str(rule["target_param"]),
                    adjustment_delta=float(rule["adjustment_delta"]),
                    action_mode=str(rule.get("action_mode", "ADD")),
                    priority=int(rule.get("priority", 50)),
                    enabled=bool(rule.get("enabled", 1)),
                    updated_at=now_ts,
                )

    def get_active_variables(self) -> List[OpenVariableRecord]:
        with self._lock:
            assert self._conn is not None
            rows = self._conn.execute(
                "SELECT var_key, var_value, var_type, domain_tag, min_bound, max_bound, description, updated_at "
                "FROM open_variables ORDER BY domain_tag ASC, var_key ASC"
            ).fetchall()
            return [
                OpenVariableRecord(
                    var_key=str(r["var_key"]),
                    var_value=float(r["var_value"]),
                    var_type=str(r["var_type"]),
                    domain_tag=str(r["domain_tag"]),
                    min_bound=float(r["min_bound"]),
                    max_bound=float(r["max_bound"]),
                    description=str(r["description"]),
                    updated_at=float(r["updated_at"]),
                )
                for r in rows
            ]

    def get_variable_map(self) -> Dict[str, float]:
        return {rec.var_key: rec.var_value for rec in self.get_active_variables()}

    def upsert_variable(
        self,
        var_key: str,
        var_value: float,
        var_type: str = "float",
        domain_tag: str = "custom",
        min_bound: float = 0.0,
        max_bound: float = 10.0,
        description: str = "",
        updated_at: Optional[float] = None,
    ) -> OpenVariableRecord:
        clean_key = var_key.strip()
        if not clean_key or not clean_key.replace("_", "").isalnum():
            raise ValueError(f"Invalid variable key: {var_key!r}")
        if not math.isfinite(var_value) or not math.isfinite(min_bound) or not math.isfinite(max_bound):
            raise ValueError("Variable values and bounds must be finite numbers")
        lo, hi = (min_bound, max_bound) if min_bound <= max_bound else (max_bound, min_bound)
        clamped_val = max(lo, min(hi, float(var_value)))
        ts = float(updated_at) if updated_at is not None else time.time()

        with self._lock:
            assert self._conn is not None
            self._conn.execute(
                """
                INSERT INTO open_variables
                    (var_key, var_value, var_type, domain_tag, min_bound, max_bound, description, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(var_key) DO UPDATE SET
                    var_value=excluded.var_value,
                    var_type=excluded.var_type,
                    domain_tag=excluded.domain_tag,
                    min_bound=excluded.min_bound,
                    max_bound=excluded.max_bound,
                    description=CASE WHEN excluded.description != '' THEN excluded.description ELSE open_variables.description END,
                    updated_at=excluded.updated_at
                """,
                (clean_key, clamped_val, var_type.strip() or "float", domain_tag.strip() or "custom", lo, hi, description.strip(), ts),
            )
            self._conn.commit()
        return OpenVariableRecord(
            var_key=clean_key,
            var_value=clamped_val,
            var_type=var_type.strip() or "float",
            domain_tag=domain_tag.strip() or "custom",
            min_bound=lo,
            max_bound=hi,
            description=description.strip(),
            updated_at=ts,
        )

    def delete_variable(self, var_key: str) -> bool:
        clean_key = var_key.strip()
        with self._lock:
            assert self._conn is not None
            cur = self._conn.execute("DELETE FROM open_variables WHERE var_key = ?", (clean_key,))
            self._conn.commit()
            return cur.rowcount > 0

    def get_active_rules(self, include_disabled: bool = False) -> List[AdaptiveRuleRecord]:
        with self._lock:
            assert self._conn is not None
            sql = (
                "SELECT rule_id, rule_name, condition_expr, target_param, action_mode, adjustment_delta, priority, enabled, updated_at "
                "FROM adaptive_rules "
                + ("" if include_disabled else "WHERE enabled = 1 ")
                + "ORDER BY priority DESC, rule_id ASC"
            )
            rows = self._conn.execute(sql).fetchall()
            return [
                AdaptiveRuleRecord(
                    rule_id=str(r["rule_id"]),
                    rule_name=str(r["rule_name"]),
                    condition_expr=str(r["condition_expr"]),
                    target_param=str(r["target_param"]),
                    action_mode=str(r["action_mode"] or "ADD").upper(),
                    adjustment_delta=float(r["adjustment_delta"]),
                    priority=int(r["priority"]),
                    enabled=bool(r["enabled"]),
                    updated_at=float(r["updated_at"]),
                )
                for r in rows
            ]

    def upsert_rule(
        self,
        rule_id: str,
        rule_name: str,
        condition_expr: str,
        target_param: str,
        adjustment_delta: float,
        priority: int = 50,
        enabled: bool = True,
        updated_at: Optional[float] = None,
        action_mode: str = "ADD",
    ) -> AdaptiveRuleRecord:
        clean_id = rule_id.strip()
        clean_param = target_param.strip()
        clean_mode = action_mode.strip().upper() or "ADD"
        if not clean_id:
            raise ValueError("rule_id cannot be empty")
        if clean_param not in ALLOWED_TARGET_PARAMS:
            raise ValueError(f"Unsupported target_param {clean_param!r}; allowed: {sorted(ALLOWED_TARGET_PARAMS)}")
        if clean_mode not in ALLOWED_ACTION_MODES:
            raise ValueError(f"Unsupported action_mode {clean_mode!r}; allowed: {sorted(ALLOWED_ACTION_MODES)}")
        if not math.isfinite(adjustment_delta):
            raise ValueError("adjustment_delta must be finite")
        ast.parse(_normalize_expr(condition_expr), mode="eval")
        ts = float(updated_at) if updated_at is not None else time.time()

        with self._lock:
            assert self._conn is not None
            self._conn.execute(
                """
                INSERT INTO adaptive_rules
                    (rule_id, rule_name, condition_expr, target_param, action_mode, adjustment_delta, priority, enabled, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(rule_id) DO UPDATE SET
                    rule_name=excluded.rule_name,
                    condition_expr=excluded.condition_expr,
                    target_param=excluded.target_param,
                    action_mode=excluded.action_mode,
                    adjustment_delta=excluded.adjustment_delta,
                    priority=excluded.priority,
                    enabled=excluded.enabled,
                    updated_at=excluded.updated_at
                """,
                (
                    clean_id,
                    rule_name.strip() or clean_id,
                    condition_expr.strip(),
                    clean_param,
                    clean_mode,
                    float(adjustment_delta),
                    int(priority),
                    1 if enabled else 0,
                    ts,
                ),
            )
            self._conn.commit()
        return AdaptiveRuleRecord(
            rule_id=clean_id,
            rule_name=rule_name.strip() or clean_id,
            condition_expr=condition_expr.strip(),
            target_param=clean_param,
            action_mode=clean_mode,
            adjustment_delta=float(adjustment_delta),
            priority=int(priority),
            enabled=bool(enabled),
            updated_at=ts,
        )

    def toggle_rule(self, rule_id: str, enabled: bool) -> bool:
        with self._lock:
            assert self._conn is not None
            cur = self._conn.execute(
                "UPDATE adaptive_rules SET enabled = ?, updated_at = ? WHERE rule_id = ?",
                (1 if enabled else 0, time.time(), rule_id.strip()),
            )
            self._conn.commit()
            return cur.rowcount > 0

    def delete_rule(self, rule_id: str) -> bool:
        with self._lock:
            assert self._conn is not None
            cur = self._conn.execute("DELETE FROM adaptive_rules WHERE rule_id = ?", (rule_id.strip(),))
            self._conn.commit()
            return cur.rowcount > 0

    def evaluate_rules(self, telemetry_env: Dict[str, float]) -> RuleEvaluationResult:
        """Hot-read SQLite variables and enabled rules, returning deterministic structured actions."""
        variables = self.get_active_variables()
        rules = self.get_active_rules(include_disabled=False)

        eval_env: Dict[str, float] = {v.var_key: v.var_value for v in variables}
        for k, v in telemetry_env.items():
            if isinstance(v, (int, float)) and math.isfinite(float(v)):
                eval_env[k] = float(v)

        # Canonical telemetry aliases so rules can reference either short or long names
        if "temp_celsius" in eval_env and "temp_c" not in eval_env:
            eval_env["temp_c"] = eval_env["temp_celsius"]
        if "temp_c" in eval_env and "temp_celsius" not in eval_env:
            eval_env["temp_celsius"] = eval_env["temp_c"]
        if "psi_critical" in eval_env and "psi_1" not in eval_env:
            eval_env["psi_1"] = eval_env["psi_critical"]
        if "psi_1" in eval_env and "psi_critical" not in eval_env:
            eval_env["psi_critical"] = eval_env["psi_1"]
        if "psi_cognitive" in eval_env and "psi_2" not in eval_env:
            eval_env["psi_2"] = eval_env["psi_cognitive"]

        triggered: List[str] = []
        deltas: Dict[str, float] = {}
        actions: List[RuleActionSpec] = []

        for rule in rules:
            try:
                matched = evaluate_condition_expr(rule.condition_expr, eval_env)
            except (SyntaxError, ValueError) as exc:
                fail_loud(
                    "open_variable_engine",
                    f"evaluate_rule({rule.rule_id})",
                    errno.EINVAL,
                    f"Malformed rule expression {rule.condition_expr!r}: {exc}",
                )
                continue
            if matched:
                triggered.append(rule.rule_id)
                actions.append(
                    RuleActionSpec(
                        rule_id=rule.rule_id,
                        target_param=rule.target_param,
                        action_mode=rule.action_mode,
                        value=rule.adjustment_delta,
                        priority=rule.priority,
                    )
                )
                if rule.action_mode == "ADD":
                    deltas[rule.target_param] = deltas.get(rule.target_param, 0.0) + rule.adjustment_delta

        if triggered:
            summary = f"{len(triggered)}/{len(rules)} rules matched ({', '.join(triggered[:3])})"
        else:
            summary = f"0/{len(rules)} rules matched (nominal profile baseline)"

        return RuleEvaluationResult(
            triggered_rule_ids=tuple(triggered),
            param_deltas=deltas,
            param_actions=tuple(actions),
            active_variable_count=len(variables),
            evaluated_rule_count=len(rules),
            reasoning_summary=summary,
        )

    def record_audit_event(
        self,
        proposal_id: int,
        semantic_context: str,
        active_rules_count: int,
        triggered_rules: Tuple[str, ...],
        proposed_kp: float,
        approved_kp: float,
        omega_global: float,
        verdict: str,
        max_rows: int = 200,
        auditor_verdict: str = "PASS",
        timestamp_ns: int = 0,
    ) -> None:
        with self._lock:
            assert self._conn is not None
            ts_ns = int(timestamp_ns) if timestamp_ns > 0 else time.monotonic_ns()
            self._conn.execute(
                """
                INSERT INTO adaptation_audit_log
                    (timestamp_utc, timestamp_ns, proposal_id, observer_regime, active_rules_count,
                     matched_rules, proposed_kp, approved_kp, omega_global, auditor_verdict, gatekeeper_verdict)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    time.time(),
                    ts_ns,
                    int(proposal_id),
                    str(semantic_context),
                    int(active_rules_count),
                    ",".join(triggered_rules),
                    round(float(proposed_kp), 4),
                    round(float(approved_kp), 4),
                    round(float(omega_global), 4),
                    str(auditor_verdict),
                    str(verdict),
                ),
            )
            self._conn.execute(
                """
                DELETE FROM adaptation_audit_log
                WHERE id NOT IN (
                    SELECT id FROM adaptation_audit_log ORDER BY id DESC LIMIT ?
                )
                """,
                (max(20, int(max_rows)),),
            )
            self._conn.commit()

    def get_recent_audit_logs(self, limit: int = 12) -> List[Dict[str, Any]]:
        with self._lock:
            assert self._conn is not None
            rows = self._conn.execute(
                """
                SELECT id, timestamp_utc, timestamp_ns, proposal_id, observer_regime, active_rules_count,
                       matched_rules, proposed_kp, approved_kp, omega_global, auditor_verdict, gatekeeper_verdict
                FROM adaptation_audit_log
                ORDER BY id DESC
                LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
            return [
                {
                    "id": int(r["id"]),
                    "timestamp_utc": round(float(r["timestamp_utc"]), 3),
                    "timestamp_ns": int(r["timestamp_ns"]),
                    "proposal_id": int(r["proposal_id"]),
                    "observer_regime": str(r["observer_regime"]),
                    "semantic_context": str(r["observer_regime"]),
                    "active_rules_count": int(r["active_rules_count"]),
                    "matched_rules": [s for s in str(r["matched_rules"]).split(",") if s],
                    "triggered_rules": [s for s in str(r["matched_rules"]).split(",") if s],
                    "proposed_kp": round(float(r["proposed_kp"]), 4),
                    "approved_kp": round(float(r["approved_kp"]), 4),
                    "omega_global": round(float(r["omega_global"]), 4),
                    "auditor_verdict": str(r["auditor_verdict"]),
                    "gatekeeper_verdict": str(r["gatekeeper_verdict"]),
                    "verdict": str(r["gatekeeper_verdict"]),
                }
                for r in rows
            ]

    def export_snapshot(self, audit_limit: int = 12) -> Dict[str, Any]:
        return {
            "db_path": str(self._db_path),
            "journal_mode": "WAL",
            "variables": [v.to_dict() for v in self.get_active_variables()],
            "rules": [r.to_dict() for r in self.get_active_rules(include_disabled=True)],
            "audit_log": self.get_recent_audit_logs(limit=audit_limit),
        }

    def close(self) -> None:
        with self._lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None
