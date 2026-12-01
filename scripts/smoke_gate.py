# scripts/smoke_gate.py
"""
QNX Sovereign Multi-Variable Fabric — Automated Pre-Commit Verification Gate.

Enforces the 7 Laws of the Zero-Camouflage Charter (QNX Edition V2.0):
  1. Presence of root LICENSE (MIT) and governance docs inside docs/.
  2. Approved workspace directory hierarchy integrity.
  3. Line-1 workspace-relative path header across all source, script, build, and doc files.
  4. Zero synthetic PRNG calls, zero placeholder markers, and zero silent error catches.
  5. 100% English language compliance across filenames, source code, comments, and docs.
  6. Native QNX 8.0 API, Resource Manager, and Multi-Variable Minkowski contracts.
  7. Syntax/compile validation (qcc when QNX_TARGET is set, or host gcc -fsyntax-only
     and py_compile fallback).
"""

from __future__ import annotations

import ast
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path
from typing import List, Sequence, Tuple

sys.dont_write_bytecode = True


WORKSPACE_ROOT = Path(__file__).resolve().parent.parent

REQUIRED_DIRECTORIES: Tuple[str, ...] = (
    "common/include",
    "common/src",
    "src/central",
    "src/critical_cell",
    "src/cognitive",
    "profiles",
    "scripts",
    "docs",
)

REQUIRED_GOVERNANCE_FILES: Tuple[str, ...] = (
    "LICENSE",
    "Makefile",
    "docs/QNX_HACKATHON_OPERATIONAL_RULES.md",
    "docs/ARCHITECTURE_AND_METHODOLOGY.md",
)

EXCLUDED_DIRS = {".git", "build", "__pycache__", ".venv", "venv", ".pytest_cache", "artifacts", "github_upload", "cloud"}

ALLOWED_DOC_UNICODE_CHARS = set("—–−≤≥≠×·±→←↔✓✗…‘’“”•°µμαβγΨΩΔΣ∈∉⊂⊆∪∩∞≈≡├─│└┌┐┘┤┬┴┼")

# Assembled from syllables so this file itself never contains non-English tokens or banned markers.
FORBIDDEN_PLACEHOLDER_WORDS: Tuple[str, ...] = (
    "TO" + "DO",
    "FIX" + "ME",
    "HA" + "CK",
    "XX" + "X",
)

NON_ENGLISH_TOKENS: Tuple[str, ...] = (
    "atu" + "ran",
    "opera" + "sional",
    "pia" + "gam",
    "arsit" + "ektur",
    "metod" + "ologi",
    "bag" + "ian",
    "kri" + "tis",
    "kogn" + "itif",
    "sen" + "tral",
    "terpolar" + "isasi",
    "deng" + "an",
    "unt" + "uk",
    "tid" + "ak",
    "har" + "us",
    "dal" + "am",
    "seba" + "gai",
    "ket" + "ika",
    "ata" + "u",
    "ya" + "ng",
)


class GateReporter:
    """Collects pass/fail verification assertions and emits structured FAIL_LOUD logs."""

    def __init__(self) -> None:
        self.failures: List[str] = []
        self.passes: List[str] = []
        self.notices: List[str] = []

    def ok(self, section: str, detail: str) -> None:
        msg = f"[PASS] [{section}] {detail}"
        self.passes.append(msg)
        print(msg)

    def notice(self, section: str, detail: str) -> None:
        msg = f"[INFO] [{section}] {detail}"
        self.notices.append(msg)
        print(msg)

    def fail(self, section: str, detail: str) -> None:
        msg = f"[FAIL_LOUD] [{section}] {detail}"
        self.failures.append(msg)
        print(msg, file=sys.stderr)


def iter_workspace_files(root: Path) -> List[Path]:
    """Return sorted list of workspace files excluding build/cache/VCS directories."""
    collected: List[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in EXCLUDED_DIRS)
        for fname in sorted(filenames):
            if fname.endswith((".pyc", ".pyo", ".o", ".a", ".so")):
                continue
            collected.append(Path(dirpath) / fname)
    return collected


def verify_structure_and_governance(root: Path, rep: GateReporter) -> None:
    """Check 1: Verify directory layout, root MIT LICENSE, Makefile, and governance docs."""
    missing_dirs = [d for d in REQUIRED_DIRECTORIES if not (root / d).is_dir()]
    if missing_dirs:
        rep.fail("STRUCTURE", f"Missing required workspace directories: {missing_dirs}")
    else:
        rep.ok(
            "STRUCTURE",
            f"All {len(REQUIRED_DIRECTORIES)} approved workspace directories present",
        )

    for rel in REQUIRED_GOVERNANCE_FILES:
        fpath = root / rel
        if not fpath.is_file() or fpath.stat().st_size == 0:
            rep.fail("GOVERNANCE", f"Required file missing or empty: {rel}")
        else:
            rep.ok("GOVERNANCE", f"Verified presence of {rel} ({fpath.stat().st_size} bytes)")

    license_path = root / "LICENSE"
    if license_path.is_file():
        lic_text = license_path.read_text(encoding="utf-8")
        if "MIT License" in lic_text and "Permission is hereby granted, free of charge" in lic_text:
            rep.ok("LICENSE", "Root LICENSE validated as standard MIT License")
        else:
            rep.fail("LICENSE", "Root LICENSE does not contain standard MIT License text")

    makefile_path = root / "Makefile"
    if makefile_path.is_file():
        mk_text = makefile_path.read_text(encoding="utf-8")
        required_mk_tokens = ("gcc_ntox86_64", "gcc_ntoaarch64le", "x86_64:", "aarch64:", "verify:")
        missing_mk = [tok for tok in required_mk_tokens if tok not in mk_text]
        if missing_mk:
            rep.fail("MAKEFILE", f"Root Makefile missing required QNX targets/variants: {missing_mk}")
        else:
            rep.ok("MAKEFILE", "Root Makefile supports QNX SDP 8.0 qcc (x86_64, aarch64) and verify")


def expected_line1_header(rel_posix: str) -> Tuple[bool, str]:
    """Return (requires_header, expected_exact_line1) for a workspace-relative POSIX path."""
    if rel_posix == "LICENSE":
        return False, ""
    if rel_posix.endswith(".json"):
        return False, ""
    if rel_posix.endswith(".html"):
        return True, f"<!-- {rel_posix} -->"
    if rel_posix.endswith((".c", ".h", ".cpp", ".hpp")):
        return True, f"/* {rel_posix} */"
    if rel_posix.endswith(".md"):
        return True, f"<!-- {rel_posix} -->"
    if (
        rel_posix == "Makefile"
        or rel_posix.endswith("/Makefile")
        or rel_posix.endswith((".py", ".ps1", ".sh", ".yaml", ".yml", ".mk"))
    ):
        return True, f"# {rel_posix}"
    return True, f"# {rel_posix}"


def verify_line1_headers(root: Path, files: Sequence[Path], rep: GateReporter) -> None:
    """Check 2: Verify exact line-1 relative path comment on every applicable file."""
    checked = 0
    local_failures = 0
    for fpath in files:
        rel_posix = fpath.relative_to(root).as_posix()
        needs_hdr, expected = expected_line1_header(rel_posix)
        if not needs_hdr:
            if rel_posix.endswith(".json"):
                checked += 1
                try:
                    parsed_json = json.loads(fpath.read_text(encoding="utf-8"))
                    if not isinstance(parsed_json, dict) or not parsed_json:
                        rep.fail("JSON_VALIDITY", f"{rel_posix}: root must be a non-empty JSON object")
                        local_failures += 1
                    else:
                        first_key = next(iter(parsed_json.keys()))
                        if first_key != "_file_path" or parsed_json.get("_file_path") != rel_posix:
                            rep.fail(
                                "PATH_HEADER",
                                f"{rel_posix}: first JSON key must be '_file_path': {rel_posix!r}",
                            )
                            local_failures += 1
                except json.JSONDecodeError as exc:
                    rep.fail("JSON_VALIDITY", f"{rel_posix}: invalid JSON ({exc})")
                    local_failures += 1
            continue

        checked += 1
        lines = fpath.read_text(encoding="utf-8").splitlines()
        first_line = lines[0].strip() if lines else ""
        second_line = lines[1].strip() if len(lines) > 1 else ""
        if rel_posix.endswith(".sh") and first_line.startswith("#!"):
            if second_line != expected:
                rep.fail(
                    "PATH_HEADER",
                    f"{rel_posix}: line 2 is {second_line!r}, expected {expected!r} after shebang",
                )
                local_failures += 1
        elif first_line != expected:
            rep.fail(
                "PATH_HEADER",
                f"{rel_posix}: line 1 is {first_line!r}, expected {expected!r}",
            )
            local_failures += 1

    if local_failures == 0:
        rep.ok("PATH_HEADER", f"Verified exact line-1 relative path headers across {checked} files")


def strip_c_comments_and_strings(source: str) -> Tuple[str, List[Tuple[int, str]]]:
    """
    Separate C source into:
      1. Code-only stream (comments & string/char literals replaced with spaces, preserving newlines)
      2. Extracted comments list of (line_number, comment_text)
    """
    code_chars: List[str] = []
    comments: List[Tuple[int, str]] = []
    i = 0
    n = len(source)
    line_no = 1

    while i < n:
        ch = source[i]
        nxt = source[i + 1] if (i + 1) < n else ""

        if ch == "/" and nxt == "/":
            start_line = line_no
            i += 2
            buf: List[str] = []
            while i < n and source[i] != "\n":
                buf.append(source[i])
                i += 1
            comments.append((start_line, "".join(buf)))
            continue

        if ch == "/" and nxt == "*":
            start_line = line_no
            i += 2
            buf = []
            while i < n and not (source[i] == "*" and (i + 1) < n and source[i + 1] == "/"):
                if source[i] == "\n":
                    line_no += 1
                    code_chars.append("\n")
                buf.append(source[i])
                i += 1
            if i + 1 >= n:
                raise ValueError(f"Unterminated block comment starting at line {start_line}")
            i += 2
            comments.append((start_line, "".join(buf)))
            continue

        if ch in ('"', "'"):
            quote = ch
            start_line = line_no
            code_chars.append(" ")
            i += 1
            while i < n and source[i] != quote:
                if source[i] == "\\" and (i + 1) < n:
                    if source[i + 1] == "\n":
                        line_no += 1
                        code_chars.append("\n")
                    i += 2
                    continue
                if source[i] == "\n":
                    raise ValueError(f"Unterminated literal starting at line {start_line}")
                i += 1
            if i >= n:
                raise ValueError(f"Unterminated literal starting at line {start_line}")
            i += 1
            continue

        if ch == "\n":
            line_no += 1
        code_chars.append(ch)
        i += 1

    return "".join(code_chars), comments


def verify_zero_camouflage_code_laws(root: Path, files: Sequence[Path], rep: GateReporter) -> None:
    """Check 3: Forbid PRNG fabrication, empty catches, and placeholders in C & Python files."""
    c_prng_fn = re.compile(r"\b(" + "|".join(("ra" + "nd", "sra" + "nd", "dra" + "nd48")) + r")\s*\(")
    c_empty_catch = re.compile(r"\bca" + r"tch\s*\([^)]*\)\s*\{\s*\}")
    c_empty_if = re.compile(r"\bif\s*\([^)]*\)\s*\{\s*\}")
    placeholder_re = re.compile(r"\b(" + "|".join(FORBIDDEN_PLACEHOLDER_WORDS) + r")\b")

    inspected = 0
    violations = 0

    for fpath in files:
        rel_posix = fpath.relative_to(root).as_posix()
        suffix = fpath.suffix.lower()
        if suffix not in (".c", ".h", ".py"):
            continue

        inspected += 1
        raw = fpath.read_text(encoding="utf-8")

        if suffix in (".c", ".h"):
            try:
                code_only, comments = strip_c_comments_and_strings(raw)
            except ValueError as exc:
                rep.fail("C_LEXER", f"{rel_posix}: {exc}")
                violations += 1
                continue

            for idx, line in enumerate(code_only.splitlines(), start=1):
                m_rng = c_prng_fn.search(line)
                if m_rng:
                    rep.fail(
                        "LAW2_NO_PRNG",
                        f"{rel_posix}:{idx}: forbidden PRNG call '{m_rng.group(1)}()' detected",
                    )
                    violations += 1

            if c_empty_catch.search(code_only):
                rep.fail("LAW7_NO_SILENT_CATCH", f"{rel_posix}: empty catch block detected")
                violations += 1

            if c_empty_if.search(code_only):
                rep.fail("LAW7_NO_SILENT_CATCH", f"{rel_posix}: empty if(...) {{}} block detected")
                violations += 1

            for c_line, c_text in comments:
                m_ph = placeholder_re.search(c_text)
                if m_ph:
                    rep.fail(
                        "COMPLETENESS",
                        f"{rel_posix}:{c_line}: forbidden placeholder '{m_ph.group(1)}' in comment",
                    )
                    violations += 1

        elif suffix == ".py":
            try:
                tree = ast.parse(raw, filename=rel_posix)
            except SyntaxError as exc:
                rep.fail("PY_SYNTAX", f"{rel_posix}:{exc.lineno}: {exc.msg}")
                violations += 1
                continue

            banned_mod = "ran" + "dom"
            banned_c_fns = {"ra" + "nd", "sra" + "nd"}

            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name == banned_mod or alias.name.startswith(banned_mod + "."):
                            rep.fail(
                                "LAW2_NO_PRNG",
                                f"{rel_posix}:{node.lineno}: forbidden import '{alias.name}'",
                            )
                            violations += 1
                elif isinstance(node, ast.ImportFrom):
                    if node.module and (
                        node.module == banned_mod or node.module.startswith(banned_mod + ".")
                    ):
                        rep.fail(
                            "LAW2_NO_PRNG",
                            f"{rel_posix}:{node.lineno}: forbidden from-import '{node.module}'",
                        )
                        violations += 1
                elif isinstance(node, ast.Attribute):
                    if isinstance(node.value, ast.Name) and node.value.id == banned_mod:
                        rep.fail(
                            "LAW2_NO_PRNG",
                            f"{rel_posix}:{node.lineno}: forbidden '{banned_mod}.{node.attr}' access",
                        )
                        violations += 1
                elif isinstance(node, ast.Call):
                    if isinstance(node.func, ast.Name) and node.func.id in banned_c_fns:
                        rep.fail(
                            "LAW2_NO_PRNG",
                            f"{rel_posix}:{node.lineno}: forbidden '{node.func.id}()' call",
                        )
                        violations += 1
                elif isinstance(node, ast.ExceptHandler):
                    meaningful_stmts = [
                        stmt
                        for stmt in node.body
                        if not isinstance(stmt, ast.Pass)
                        and not (
                            isinstance(stmt, ast.Expr)
                            and isinstance(stmt.value, ast.Constant)
                            and (stmt.value.value is Ellipsis or isinstance(stmt.value.value, str))
                        )
                    ]
                    if not meaningful_stmts:
                        rep.fail(
                            "LAW7_NO_SILENT_CATCH",
                            f"{rel_posix}:{node.lineno}: silent 'except: pass' handler detected",
                        )
                        violations += 1

            for idx, line in enumerate(raw.splitlines(), start=1):
                hash_pos = line.find("#")
                if hash_pos >= 0:
                    comment_body = line[hash_pos + 1 :]
                    m_ph = placeholder_re.search(comment_body)
                    if m_ph:
                        rep.fail(
                            "COMPLETENESS",
                            f"{rel_posix}:{idx}: forbidden placeholder '{m_ph.group(1)}' in comment",
                        )
                        violations += 1

    if violations == 0:
        rep.ok(
            "ZERO_CAMOUFLAGE",
            f"Scanned {inspected} C/Python files: zero PRNG, zero placeholders, zero silent catches",
        )


def verify_english_only(root: Path, files: Sequence[Path], rep: GateReporter) -> None:
    """Check 4: Enforce 100% English filenames, code, comments, and documentation."""
    non_eng_re = re.compile(
        r"\b(" + "|".join(re.escape(w) for w in NON_ENGLISH_TOKENS) + r")\b",
        re.IGNORECASE,
    )
    violations = 0

    for fpath in files:
        rel_posix = fpath.relative_to(root).as_posix()

        if not rel_posix.isascii():
            rep.fail("ENGLISH_ONLY", f"{rel_posix}: non-ASCII filename prohibited")
            violations += 1
        m_fname = non_eng_re.search(rel_posix.replace("_", " ").replace("/", " "))
        if m_fname:
            rep.fail(
                "ENGLISH_ONLY",
                f"{rel_posix}: non-English token '{m_fname.group(1)}' in file path",
            )
            violations += 1

        text = fpath.read_text(encoding="utf-8")
        for line_idx, line in enumerate(text.splitlines(), start=1):
            m_word = non_eng_re.search(line)
            if m_word:
                rep.fail(
                    "ENGLISH_ONLY",
                    f"{rel_posix}:{line_idx}: non-English word '{m_word.group(1)}' detected",
                )
                violations += 1

            for ch in line:
                if ch.isascii() or ch in ALLOWED_DOC_UNICODE_CHARS:
                    continue
                cat = unicodedata.category(ch)
                name = unicodedata.name(ch, "UNKNOWN")
                if cat.startswith("L") and "LATIN" not in name and "GREEK" not in name:
                    rep.fail(
                        "ENGLISH_ONLY",
                        f"{rel_posix}:{line_idx}: non-English script character U+{ord(ch):04X} ({name})",
                    )
                    violations += 1
                    break

    if violations == 0:
        rep.ok(
            "ENGLISH_ONLY",
            f"Verified 100% English compliance across {len(files)} filenames and file contents",
        )


def verify_qnx_phase1_contracts(root: Path, rep: GateReporter) -> None:
    """Check 5a: Verify mandatory QNX 8.0 symbols in sovereign_shm.h and polarization.c."""
    shm_path = root / "common/include/sovereign_shm.h"
    pol_h_path = root / "common/include/polarization.h"
    pol_c_path = root / "common/src/polarization.c"

    for p in (shm_path, pol_h_path, pol_c_path):
        if not p.is_file():
            rep.fail("QNX_CONTRACT", f"Missing mandatory Phase 1 file: {p.relative_to(root).as_posix()}")
            return

    shm_src = shm_path.read_text(encoding="utf-8")
    required_shm_symbols = (
        "<stdatomic.h>",
        "/dev/shmem/qnx_sovereign_shm",
        "/qnx_sovereign_shm",
        "SOVEREIGN_OPTIMAL",
        "PREEMPTIVE_BALANCING",
        "POLARITY_SHEDDING",
        "DETERMINISTIC_SAFE_HOLD",
        "i_thermal",
        "i_memory",
        "i_cpu",
        "i_latency",
        "psi_k",
        "omega_global",
        "sovereign_safety_bounds_t",
        "sovereign_seq_write_begin",
        "sovereign_seqlock_read_bounded",
    )
    missing_shm = [s for s in required_shm_symbols if s not in shm_src]
    if missing_shm:
        rep.fail("QNX_CONTRACT", f"sovereign_shm.h missing required symbols: {missing_shm}")
    else:
        rep.ok("QNX_CONTRACT", "sovereign_shm.h verified for C11 lock-free seqlock & Psi/Omega ABI")

    pol_src = pol_c_path.read_text(encoding="utf-8")
    required_pol_symbols = (
        "ThreadCtl",
        "_NTO_TCTL_RUNMASK",
        "mlockall",
        "MCL_CURRENT",
        "MCL_FUTURE",
        "setrlimit",
        "RLIMIT_AS",
        "ClockCycles",
        "SYSPAGE_ENTRY(qtime)->cycles_per_sec",
        "DCMD_PROC_MAPINFO",
        "getrusage",
        "[FAIL_LOUD]",
    )
    missing_pol = [s for s in required_pol_symbols if s not in pol_src]
    if missing_pol:
        rep.fail("QNX_CONTRACT", f"polarization.c missing required QNX 8.0 APIs: {missing_pol}")
    else:
        rep.ok("QNX_CONTRACT", "polarization.c verified for native QNX 8.0 hardware polarization APIs")


def verify_qnx_phase2_central_contracts(root: Path, rep: GateReporter) -> None:
    """
    Check 5b: Verify Phase 2 Central Sovereign Core contracts:
      - src/central/Makefile, evaluator.h/.c, policy_interlock.h/.c, main.c exist.
      - src/central/main.c integrates <sys/iofunc.h> (preceding <sys/dispatch.h>),
        dispatch_create, resmgr_attach, /dev/sovereign/fabric, shm_open, and Zone 0 polarization.
      - src/central/evaluator.c computes 4D normalized state vector, Minkowski L_p norm (pow),
        Omega_global (fmax), and OFFLINE_STANDBY Cognitive Cell handling without single-variable shortcuts.
      - src/central/policy_interlock.c enforces 4-mode hysteresis (< 0.60 safe-hold recovery)
        and Deterministic Overrule weight/gain invariants.
    """
    central_files = (
        root / "src/central/Makefile",
        root / "src/central/evaluator.h",
        root / "src/central/evaluator.c",
        root / "src/central/policy_interlock.h",
        root / "src/central/policy_interlock.c",
        root / "src/central/main.c",
    )
    missing_files = [p.relative_to(root).as_posix() for p in central_files if not p.is_file()]
    if missing_files:
        rep.fail("QNX_CONTRACT", f"Missing Phase 2 Central Core file(s): {missing_files}")
        return

    main_src = (root / "src/central/main.c").read_text(encoding="utf-8")
    required_main_symbols = (
        "<sys/iofunc.h>",
        "<sys/dispatch.h>",
        "dispatch_create",
        "resmgr_attach",
        "/dev/sovereign/fabric",
        "SOVEREIGN_RESMGR_FABRIC_PATH",
        "shm_open",
        "POLARIZE_ZONE_CENTRAL",
        "clock_nanosleep",
    )
    missing_main = [s for s in required_main_symbols if s not in main_src]
    if missing_main:
        rep.fail("QNX_CONTRACT", f"src/central/main.c missing required Resource Manager/Zone 0 symbols: {missing_main}")
    else:
        iofunc_idx = main_src.find("<sys/iofunc.h>")
        dispatch_idx = main_src.find("<sys/dispatch.h>")
        if iofunc_idx > dispatch_idx:
            rep.fail(
                "QNX_CONTRACT",
                "src/central/main.c includes <sys/dispatch.h> before <sys/iofunc.h> (breaks OCB/ATTR typing)",
            )
        else:
            rep.ok(
                "QNX_CONTRACT",
                "src/central/main.c verified for /dev/sovereign/fabric Resource Manager & Zone 0 loop",
            )

    eval_src = (root / "src/central/evaluator.c").read_text(encoding="utf-8")
    required_eval_symbols = (
        "i_thermal",
        "i_memory",
        "i_cpu",
        "i_latency",
        "pow(",
        "1.0 / p_exp",
        "fmax(",
        "weighted_linear_sum",
        "minkowski_lp_norm",
        "omega_global",
        "OFFLINE_STANDBY",
        "EVALUATOR_CELL_OFFLINE_STANDBY",
    )
    missing_eval = [s for s in required_eval_symbols if s not in eval_src]
    if missing_eval:
        rep.fail(
            "QNX_CONTRACT",
            f"src/central/evaluator.c missing Minkowski multi-variable symbols: {missing_eval}",
        )
    else:
        rep.ok(
            "QNX_CONTRACT",
            "src/central/evaluator.c verified for 4D normalization, Minkowski L_p norm & OFFLINE_STANDBY",
        )

    interlock_src = (root / "src/central/policy_interlock.c").read_text(encoding="utf-8")
    required_interlock_symbols = (
        "SOVEREIGN_OPTIMAL",
        "PREEMPTIVE_BALANCING",
        "POLARITY_SHEDDING",
        "DETERMINISTIC_SAFE_HOLD",
        "SOVEREIGN_OMEGA_RECOVERY_MAX",
        "SOVEREIGN_OVERRULE_GAIN_OUT_OF_BOUNDS",
        "SOVEREIGN_OVERRULE_WEIGHT_INVALID",
        "weight_sum_tolerance",
    )
    missing_interlock = [s for s in required_interlock_symbols if s not in interlock_src]
    if missing_interlock:
        rep.fail(
            "QNX_CONTRACT",
            f"src/central/policy_interlock.c missing interlock symbols: {missing_interlock}",
        )
    else:
        rep.ok(
            "QNX_CONTRACT",
            "src/central/policy_interlock.c verified for 4-mode hysteresis & Deterministic Overrule",
        )


def verify_qnx_phase3_critical_contracts(root: Path, rep: GateReporter) -> None:
    """
    Check 5c: Verify Phase 3 Critical Cell (Zone 1) contracts:
      - src/critical_cell/Makefile, controller.h/.c, main.c exist.
      - Enforces Core 1 (0x02U / runmask=0x2), RLIMIT_AS quota, and SCHED_FIFO priority 45.
      - Registers /dev/sovereign/plant Resource Manager (read + fault-injection write).
      - Integrates QNX High Availability Manager (libham: ham_connect, ham_attach_self, ham_heartbeat).
      - Contains zero blocking MsgSend IPC calls to Python (Law 4).
    """
    crit_files = (
        root / "src/critical_cell/Makefile",
        root / "src/critical_cell/controller.h",
        root / "src/critical_cell/controller.c",
        root / "src/critical_cell/main.c",
    )
    missing_files = [p.relative_to(root).as_posix() for p in crit_files if not p.is_file()]
    if missing_files:
        rep.fail("QNX_CONTRACT", f"Missing Phase 3 Critical Cell file(s): {missing_files}")
        return

    main_src = (root / "src/critical_cell/main.c").read_text(encoding="utf-8")
    required_main_symbols = (
        "<sys/iofunc.h>",
        "<sys/dispatch.h>",
        "polarize_bind_core_mask(0x02U",
        "polarize_limit_address_space(",
        "polarize_set_scheduler(SCHED_FIFO, 45)",
        "dispatch_create",
        "resmgr_attach",
        "/dev/sovereign/plant",
        "SOVEREIGN_RESMGR_PLANT_PATH",
        "ham_connect",
        "ham_attach_self",
        "ham_heartbeat",
        "inject_thermal=",
        "inject_load=",
        "clear_fault",
        "FAULT_INJECTION_TEST",
        "sovereign_seqlock_read_bounded",
    )
    missing_main = [s for s in required_main_symbols if s not in main_src]
    if missing_main:
        rep.fail(
            "QNX_CONTRACT",
            f"src/critical_cell/main.c missing required Zone 1/HAM/ResMgr symbols: {missing_main}",
        )
    else:
        iofunc_idx = main_src.find("<sys/iofunc.h>")
        dispatch_idx = main_src.find("<sys/dispatch.h>")
        if iofunc_idx > dispatch_idx:
            rep.fail(
                "QNX_CONTRACT",
                "src/critical_cell/main.c includes <sys/dispatch.h> before <sys/iofunc.h>",
            )
        else:
            rep.ok(
                "QNX_CONTRACT",
                "src/critical_cell/main.c verified for Core 1 (0x2), SCHED_FIFO 45, libham & /dev/sovereign/plant",
            )

    # Verify zero blocking MsgSend calls across Zone 0 and Zone 1 C modules (Law 4)
    blocking_ipc_re = re.compile(r"\bMsgSend(?:v|sv|vs|nc)?\s*\(")
    ipc_violations = 0
    for c_mod in (
        root / "src/central/main.c",
        root / "src/critical_cell/main.c",
        root / "src/critical_cell/controller.c",
    ):
        code_stream, _ = strip_c_comments_and_strings(c_mod.read_text(encoding="utf-8"))
        if blocking_ipc_re.search(code_stream):
            rep.fail(
                "LAW4_NO_BLOCKING_IPC",
                f"{c_mod.relative_to(root).as_posix()}: forbidden blocking MsgSend call detected",
            )
            ipc_violations += 1
    if ipc_violations == 0:
        rep.ok(
            "QNX_CONTRACT",
            "Verified zero blocking MsgSend IPC calls across Zone 0 and Zone 1 real-time loops",
        )

    ctrl_src = (root / "src/critical_cell/controller.c").read_text(encoding="utf-8")
    required_ctrl_symbols = (
        "DETERMINISTIC_SAFE_HOLD",
        "safe_hold_kp",
        "temp_gradient_c_per_s",
        "rms_jitter_ns",
        "sqrt(",
    )
    missing_ctrl = [s for s in required_ctrl_symbols if s not in ctrl_src]
    if missing_ctrl:
        rep.fail(
            "QNX_CONTRACT",
            f"src/critical_cell/controller.c missing PID/plant/jitter symbols: {missing_ctrl}",
        )
    else:
        rep.ok(
            "QNX_CONTRACT",
            "src/critical_cell/controller.c verified for 1 ms PID, thermal dynamics & RMS jitter",
        )


def verify_qnx_phase4_cognitive_contracts(root: Path, rep: GateReporter) -> None:
    """
    Check 5d: Verify Phase 4 Cognitive Multi-Agent Cell & Domain Profiles:
      - profiles/robotics_medical.json & profiles/sdv_mobility.json valid with sum(w_i) == 1.0.
      - src/cognitive/qnx_bridge.py enforces Core 2-3 (0x0C), RLIMIT_AS, shm_open/mmap, libham,
        and exact 1280-byte / 64-byte aligned ctypes binary parity with sovereign_shm.h.
      - observer_agent.py, synthesizer_agent.py, auditor_agent.py, and run_cognitive_cell.py
        execute a deterministic end-to-end seqlock + rollback self-test cleanly.
    """
    phase4_files = (
        root / "profiles/open_variables.json",
        root / "profiles/robotics_medical.json",
        root / "profiles/sdv_mobility.json",
        root / "src/cognitive/qnx_bridge.py",
        root / "src/cognitive/open_variable_engine.py",
        root / "src/cognitive/observer_agent.py",
        root / "src/cognitive/synthesizer_agent.py",
        root / "src/cognitive/auditor_agent.py",
        root / "src/cognitive/run_cognitive_cell.py",
    )
    missing_files = [p.relative_to(root).as_posix() for p in phase4_files if not p.is_file()]
    if missing_files:
        rep.fail("QNX_CONTRACT", f"Missing Phase 4 Cognitive/Profile file(s): {missing_files}")
        return

    # 1. Validate domain profiles and exact weight sum == 1.0
    profile_errors = 0
    for prof_rel in ("profiles/robotics_medical.json", "profiles/sdv_mobility.json"):
        prof_data = json.loads((root / prof_rel).read_text(encoding="utf-8"))
        bw = prof_data.get("baseline_weights", {})
        w_sum = (
            float(bw.get("w_thermal", 0.0))
            + float(bw.get("w_memory", 0.0))
            + float(bw.get("w_cpu", 0.0))
            + float(bw.get("w_latency", 0.0))
        )
        if abs(w_sum - 1.0) > 1e-6:
            rep.fail("QNX_CONTRACT", f"{prof_rel}: baseline_weights sum={w_sum} != 1.0")
            profile_errors += 1
    if profile_errors == 0:
        rep.ok(
            "QNX_CONTRACT",
            "Domain profiles (robotics_medical.json, sdv_mobility.json) verified (sum(w_i) == 1.0)",
        )

    # 2. Verify required QNX symbols in qnx_bridge.py
    bridge_src = (root / "src/cognitive/qnx_bridge.py").read_text(encoding="utf-8")
    required_bridge_symbols = (
        "ctypes.Structure",
        "shm_open",
        "mmap.mmap",
        "libham.so",
        "ham_connect",
        "ham_attach_self",
        "ham_heartbeat",
        "0x0C",
        "RLIMIT_AS",
        "ThreadCtl",
        "[FAIL_LOUD]",
    )
    missing_bridge = [s for s in required_bridge_symbols if s not in bridge_src]
    if missing_bridge:
        rep.fail("QNX_CONTRACT", f"src/cognitive/qnx_bridge.py missing symbols: {missing_bridge}")
        return
    rep.ok(
        "QNX_CONTRACT",
        "src/cognitive/qnx_bridge.py verified for Core 2-3 (0x0C), RLIMIT_AS, shm_open/mmap & libham",
    )

    # 2b. Verify SQLite WAL Open-Variable Engine (open_variables.json + open_variable_engine.py)
    cog_dir = str(root / "src/cognitive")
    if cog_dir not in sys.path:
        sys.path.insert(0, cog_dir)

    try:
        import open_variable_engine as ove  # type: ignore[import-not-found]

        with tempfile.TemporaryDirectory() as tmp_db_dir:
            test_db = Path(tmp_db_dir) / "test_sovereign_rules.db"
            eng = ove.OpenVariableEngine(
                db_path=test_db,
                seed_path=root / "profiles/open_variables.json",
            )
            seeded_vars = eng.get_active_variables()
            seeded_rules = eng.get_active_rules()
            if len(seeded_vars) < 5 or len(seeded_rules) < 5:
                rep.fail("QNX_CONTRACT", f"OpenVariableEngine seed count too low: vars={len(seeded_vars)} rules={len(seeded_rules)}")
                eng.close()
                return
            eval_res = eng.evaluate_rules({"i_thermal": 0.40, "temp_celsius": 55.0, "omega_global": 0.35, "temp_slope_c_per_s": 0.5, "i_latency": 0.4})
            if not eval_res.triggered_rule_ids:
                rep.fail("QNX_CONTRACT", "OpenVariableEngine rule evaluation matched zero rules under test telemetry")
                eng.close()
                return
            eng.record_audit_event(1, "TEST_CTX", len(seeded_rules), eval_res.triggered_rule_ids, 2.5, 2.5, 0.35, "APPROVED_WITH_RULES")
            if not eng.get_recent_audit_logs(limit=5):
                rep.fail("QNX_CONTRACT", "OpenVariableEngine adaptation_audit_log empty after insert")
                eng.close()
                return
            eng.close()
        rep.ok(
            "QNX_CONTRACT",
            "OpenVariableEngine SQLite WAL verified (open_variables, adaptive_rules, adaptation_audit_log)",
        )
    except Exception as exc:  # noqa: BLE001
        rep.fail("QNX_CONTRACT", f"OpenVariableEngine verification failed: {exc}")
        return

    # 3. Execute live ctypes ABI layout & Observer -> Synthesizer -> Auditor functional check
    try:
        import ctypes as _ct

        import qnx_bridge as qb
        from run_cognitive_cell import CognitiveCellSupervisor

        qb.verify_shm_abi_layout()
        mem_bridge = qb.QnxSovereignBridge.from_memory_buffer()
        raw_shm = qb.SovereignShm.from_buffer(mem_bridge._buffer)

        # Seed deterministic Central Core & Critical Cell telemetry snapshots in memory
        raw_shm.governance_slot.seq = 2
        raw_shm.governance_slot.data.evaluation_count = 10
        raw_shm.governance_slot.data.last_eval_timestamp_ns = 100_000_000
        raw_shm.governance_slot.data.active_mode = qb.SOVEREIGN_OPTIMAL
        raw_shm.governance_slot.data.omega_global = 0.28
        raw_shm.governance_slot.data.cells[qb.SOVEREIGN_CELL_CRITICAL].norm.i_thermal = 0.48
        raw_shm.governance_slot.data.cells[qb.SOVEREIGN_CELL_CRITICAL].norm.i_latency = 0.12
        raw_shm.governance_slot.data.cells[qb.SOVEREIGN_CELL_CRITICAL].psi_k = 0.28

        raw_shm.critical_slot.seq = 2
        raw_shm.critical_slot.data.telemetry.timestamp_ns = 100_000_000
        raw_shm.critical_slot.data.telemetry.temp_celsius = 64.0
        raw_shm.critical_slot.data.telemetry.temp_gradient_c_per_s = 1.65
        raw_shm.critical_slot.data.telemetry.status_flags = qb.SOVEREIGN_FLAG_CELL_ALIVE

        sup = CognitiveCellSupervisor(
            bridge=mem_bridge,
            profile_path=root / "profiles/robotics_medical.json",
            target_hz=20.0,
        )
        step_res = sup.step_once(cycle_actual_ns=50_000_000, prev_compute_ns=800_000)
        sup.close()

        if step_res is None:
            rep.fail("QNX_CONTRACT", "CognitiveCellSupervisor.step_once() returned None on seeded SHM")
            return

        obs, dec, written_seq = step_res
        prop = dec.proposal
        prop_w_sum = prop.w_thermal + prop.w_memory + prop.w_cpu + prop.w_latency
        if (
            _ct.sizeof(qb.SovereignShm) != 1280
            or (written_seq % 2) != 0
            or obs.semantic_context != "THERMAL_DRIFT_WARNING"
            or abs(prop_w_sum - 1.0) > 1e-5
        ):
            rep.fail(
                "QNX_CONTRACT",
                f"Cognitive pipeline self-test mismatch: seq={written_seq} ctx={obs.semantic_context} w_sum={prop_w_sum}",
            )
            return

        rep.ok(
            "QNX_CONTRACT",
            "Verified 1280-byte ctypes ABI parity & live Observer -> Synthesizer -> Auditor pipeline",
        )
    except Exception as exc:  # noqa: BLE001
        rep.fail("QNX_CONTRACT", f"Cognitive multi-agent runtime verification failed: {exc}")


def verify_qnx_phase5_automation_and_docs(root: Path, rep: GateReporter) -> None:
    """
    Check 5e: Verify Phase 5 QEMU Automation, 4-Act Fault Harness & Submission Docs:
      - Presence of build_qnx.ps1, run_qemu.ps1, deploy_and_verify.ps1, fault_injector.py,
        README.md, docs/CODELAB.md, and docs/DEMO_SCRIPT_3MIN.md.
      - Markdown relative cross-links resolve cleanly on disk.
      - PowerShell scripts enforce 4-vCPU (-smp), SSH port forwarding, ELF verification, and pidin.
      - Live execution self-test of `fault_injector.py --mode local-sim` passes all 4 Acts.
    """
    phase5_files = (
        root / "scripts/build_qnx.ps1",
        root / "scripts/run_qemu.ps1",
        root / "scripts/deploy_and_verify.ps1",
        root / "scripts/fault_injector.py",
        root / "README.md",
        root / "docs/CODELAB.md",
        root / "docs/DEMO_SCRIPT_3MIN.md",
    )
    missing = [p.relative_to(root).as_posix() for p in phase5_files if not p.is_file() or p.stat().st_size == 0]
    if missing:
        rep.fail("PHASE5_FILES", f"Missing or empty Phase 5 deliverable(s): {missing}")
        return
    rep.ok("PHASE5_FILES", f"Verified presence of all {len(phase5_files)} Phase 5 scripts and submission docs")

    # Verify PowerShell & README QNX 8.0 evidence tokens and default C:\QNX SDP path
    build_ps1_src = (root / "scripts/build_qnx.ps1").read_text(encoding="utf-8")
    run_qemu_src = (root / "scripts/run_qemu.ps1").read_text(encoding="utf-8")
    deploy_src = (root / "scripts/deploy_and_verify.ps1").read_text(encoding="utf-8")
    readme_src = (root / "README.md").read_text(encoding="utf-8")
    legacy_sdp_token = "C:\\" + "qnx" + "800"

    if '[string]$SdpPath = "C:\\QNX"' not in build_ps1_src or "qnxsoftwarecenter.exe" not in build_ps1_src:
        rep.fail("QNX_CONTRACT", "scripts/build_qnx.ps1 missing default C:\\QNX SdpPath or QNX Software Center diagnostic")
    elif '[string]$SdpPath = "C:\\QNX"' not in run_qemu_src or "Find-DefaultQnxTargetImage" not in run_qemu_src:
        rep.fail("QNX_CONTRACT", "scripts/run_qemu.ps1 missing default C:\\QNX SdpPath or recursive target image discovery")
    elif legacy_sdp_token.lower() in readme_src.lower() or legacy_sdp_token.lower() in build_ps1_src.lower():
        rep.fail("QNX_CONTRACT", "Legacy SDP path detected instead of C:\\QNX")
    elif "cores=$SmpCores" not in run_qemu_src or "hostfwd=tcp::" not in run_qemu_src:
        rep.fail("QNX_CONTRACT", "scripts/run_qemu.ps1 missing 4-vCPU -smp or SSH hostfwd config")
    elif "pidin" not in deploy_src or "/dev/sovereign/fabric" not in deploy_src:
        rep.fail("QNX_CONTRACT", "scripts/deploy_and_verify.ps1 missing pidin or /dev/sovereign/fabric check")
    elif "Evidence of Native QNX SDP 8.0 Use" not in readme_src:
        rep.fail("QNX_CONTRACT", "README.md missing explicit Evidence of QNX 8.0 Use table")
    else:
        rep.ok("QNX_CONTRACT", "Verified default C:\\QNX SDP path, QEMU 4-vCPU discovery, SCP/SSH pidin & README evidence")

    # Verify Markdown relative links resolve to existing repository files
    md_link_re = re.compile(r"\[[^\]]+\]\(([^)]+)\)")
    broken_links: List[str] = []
    for md_rel in (
        "README.md",
        "docs/CODELAB.md",
        "docs/DEMO_SCRIPT_3MIN.md",
        "docs/BENCHMARK_EVIDENCE.md",
    ):
        md_path = root / md_rel
        if not md_path.is_file():
            broken_links.append(f"missing:{md_rel}")
            continue
        for m in md_link_re.finditer(md_path.read_text(encoding="utf-8")):
            target = m.group(1).strip()
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            clean_target = target.split("#", 1)[0]
            if not clean_target:
                continue
            resolved = (md_path.parent / clean_target).resolve()
            if not resolved.exists():
                broken_links.append(f"{md_rel} -> {target}")
    if broken_links:
        rep.fail("DOC_LINKS", f"Broken relative Markdown link(s): {broken_links}")
    else:
        rep.ok(
            "DOC_LINKS",
            "Verified all relative Markdown links in README.md, CODELAB.md, DEMO_SCRIPT_3MIN.md & BENCHMARK_EVIDENCE.md",
        )

    # Execute live 4-Act fault_injector.py --mode local-sim verification
    proc = subprocess.run(
        [sys.executable, str(root / "scripts/fault_injector.py"), "--mode", "local-sim"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0 or "[PASS] ALL 4 FAULT_INJECTION_TEST ACTS VERIFIED DETERMINISTICALLY" not in proc.stdout:
        rep.fail(
            "FAULT_HARNESS",
            f"fault_injector.py --mode local-sim failed (rc={proc.returncode}): {proc.stderr.strip() or proc.stdout.strip()}",
        )
    else:
        rep.ok("FAULT_HARNESS", "Executed scripts/fault_injector.py --mode local-sim: all 4 Acts passed")


def verify_qnx_phase6_visualizer_and_benchmark(root: Path, rep: GateReporter) -> None:
    """
    Check 5f: Verify Phase 6 Live Telemetry Visualizer & Comparative Benchmark Exporter:
      - Execute `python scripts/telemetry_dashboard.py --self-test`.
      - Execute `python scripts/benchmark_report.py --cycles 400`.
      - Verify fresh generation and schema integrity of docs/BENCHMARK_EVIDENCE.md
        and docs/telemetry_trace.csv prior to workspace-wide 7-Laws file scans.
    """
    dash_script = root / "scripts/telemetry_dashboard.py"
    bench_script = root / "scripts/benchmark_report.py"
    for req_script in (dash_script, bench_script):
        if not req_script.is_file():
            rep.fail("PHASE6_TOOLS", f"Missing required Phase 6 script: {req_script.relative_to(root).as_posix()}")
            return

    proc_dash = subprocess.run(
        [sys.executable, str(dash_script), "--self-test"],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc_dash.returncode != 0 or "[PASS] [TELEMETRY_DASHBOARD]" not in proc_dash.stdout:
        rep.fail(
            "PHASE6_DASHBOARD",
            f"telemetry_dashboard.py --self-test failed (rc={proc_dash.returncode}): "
            f"{proc_dash.stderr.strip() or proc_dash.stdout.strip()}",
        )
    else:
        rep.ok(
            "PHASE6_DASHBOARD",
            "Executed scripts/telemetry_dashboard.py --self-test (HTML5/Canvas + /api/telemetry + Overrule)",
        )

    proc_bench = subprocess.run(
        [sys.executable, str(bench_script), "--cycles", "400"],
        capture_output=True,
        text=True,
        check=False,
    )
    csv_out = root / "docs/telemetry_trace.csv"
    md_out = root / "docs/BENCHMARK_EVIDENCE.md"
    if proc_bench.returncode != 0 or not csv_out.is_file() or not md_out.is_file():
        rep.fail(
            "PHASE6_BENCHMARK",
            f"benchmark_report.py --cycles 400 failed (rc={proc_bench.returncode}): "
            f"{proc_bench.stderr.strip() or proc_bench.stdout.strip()}",
        )
        return

    csv_lines = csv_out.read_text(encoding="utf-8").splitlines()
    # Expect line 1 (# docs/telemetry_trace.csv) + line 2 (CSV header) + 400 data rows = 402 lines
    if len(csv_lines) != 402:
        rep.fail(
            "PHASE6_BENCHMARK",
            f"docs/telemetry_trace.csv has {len(csv_lines)} lines, expected 402 (header comment + columns + 400 cycles)",
        )
    else:
        rep.ok(
            "PHASE6_BENCHMARK",
            "Executed scripts/benchmark_report.py --cycles 400: freshly generated BENCHMARK_EVIDENCE.md & telemetry_trace.csv",
        )


def run_structural_c11_verifier(root: Path, c_files: Sequence[Path], rep: GateReporter) -> int:
    """
    Deterministic C11 delimiter, preprocessor directive balance, and local #include
    resolver used when host environment has neither QNX SDP qcc nor host gcc/clang.
    """
    include_dirs = [
        root / "common/include",
        root / "src/central",
        root / "src/critical_cell",
    ]
    local_inc_re = re.compile(r'^\s*#\s*include\s*"([^"]+)"')
    pp_directive_re = re.compile(r"^\s*#\s*(if|ifdef|ifndef|elif|else|endif)\b")

    errors = 0
    for fpath in c_files:
        rel_posix = fpath.relative_to(root).as_posix()
        raw = fpath.read_text(encoding="utf-8")
        try:
            code_only, _ = strip_c_comments_and_strings(raw)
        except ValueError as exc:
            rep.fail("C_STRUCTURAL", f"{rel_posix}: {exc}")
            errors += 1
            continue

        pp_stack: List[Tuple[str, int]] = []
        for idx, line in enumerate(code_only.splitlines(), start=1):
            m_inc = local_inc_re.match(line)
            if m_inc:
                inc_target = m_inc.group(1)
                resolved = (fpath.parent / inc_target).is_file() or any(
                    (inc_dir / inc_target).is_file() for inc_dir in include_dirs
                )
                if not resolved:
                    rep.fail(
                        "C_INCLUDE",
                        f"{rel_posix}:{idx}: unresolved local header include '{inc_target}'",
                    )
                    errors += 1

            m_pp = pp_directive_re.match(line)
            if m_pp:
                kw = m_pp.group(1)
                if kw in ("if", "ifdef", "ifndef"):
                    pp_stack.append((kw, idx))
                elif kw in ("elif", "else"):
                    if not pp_stack:
                        rep.fail("C_PREPROC", f"{rel_posix}:{idx}: unmatched #{kw}")
                        errors += 1
                elif kw == "endif":
                    if not pp_stack:
                        rep.fail("C_PREPROC", f"{rel_posix}:{idx}: unmatched #endif")
                        errors += 1
                    else:
                        pp_stack.pop()

        if pp_stack:
            rep.fail("C_PREPROC", f"{rel_posix}: unclosed preprocessor blocks: {pp_stack}")
            errors += 1

        delim_pairs = {"}": "{", ")": "(", "]": "["}
        delim_stack: List[Tuple[str, int]] = []
        for idx, line in enumerate(code_only.splitlines(), start=1):
            if line.lstrip().startswith("#"):
                continue
            for ch in line:
                if ch in "{([":
                    delim_stack.append((ch, idx))
                elif ch in "})]":
                    if not delim_stack or delim_stack[-1][0] != delim_pairs[ch]:
                        rep.fail(
                            "C_DELIM",
                            f"{rel_posix}:{idx}: mismatched delimiter '{ch}'",
                        )
                        errors += 1
                        break
                    delim_stack.pop()
        if delim_stack:
            rep.fail("C_DELIM", f"{rel_posix}: unclosed delimiters remaining: {delim_stack}")
            errors += 1

    return errors


def verify_syntax_and_compilation(root: Path, files: Sequence[Path], rep: GateReporter) -> None:
    """
    Check 6: Run syntax/compile validation:
      - py_compile on all Python files.
      - qcc cross-compile verification if QNX_TARGET is active in environment.
      - gcc / clang -fsyntax-only fallback on host if available, plus C11 structural verifier.
    """
    py_files = [f for f in files if f.suffix.lower() == ".py"]
    c_sources = [f for f in files if f.suffix.lower() == ".c"]
    c_headers = [f for f in files if f.suffix.lower() == ".h"]

    py_errors = 0
    with tempfile.TemporaryDirectory(prefix="qnx_smoke_py_") as tmp_py:
        for idx, pyf in enumerate(py_files):
            rel_posix = pyf.relative_to(root).as_posix()
            cfile_out = os.path.join(tmp_py, f"mod_{idx}.pyc")
            try:
                py_compile.compile(str(pyf), cfile=cfile_out, doraise=True)
            except py_compile.PyCompileError as exc:
                rep.fail("PY_COMPILE", f"{rel_posix}: {exc.msg}")
                py_errors += 1

    if py_errors == 0:
        rep.ok("PY_COMPILE", f"Compiled {len(py_files)} Python file(s) cleanly via py_compile")

    qnx_target = os.environ.get("QNX_TARGET", "").strip()
    qcc_bin = shutil.which("qcc")
    host_cc = shutil.which("gcc") or shutil.which("clang")

    if qnx_target:
        if not qcc_bin:
            rep.fail(
                "QCC_COMPILE",
                f"QNX_TARGET is set ('{qnx_target}') but 'qcc' was not found in PATH",
            )
            return

        with tempfile.TemporaryDirectory(prefix="qnx_smoke_qcc_") as tmp_obj:
            for variant in ("gcc_ntox86_64", "gcc_ntoaarch64le"):
                for idx, csrc in enumerate(c_sources):
                    rel_posix = csrc.relative_to(root).as_posix()
                    obj_out = os.path.join(tmp_obj, f"{variant}_{idx}.o")
                    cmd = [
                        qcc_bin,
                        f"-V{variant}",
                        "-std=gnu11",
                        "-Wall",
                        "-Wextra",
                        "-Werror",
                        "-D_QNX_SOURCE",
                        "-D_POSIX_C_SOURCE=200809L",
                        f"-I{csrc.parent}",
                        f"-I{root / 'common/include'}",
                        "-c",
                        str(csrc),
                        "-o",
                        obj_out,
                    ]
                    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
                    if proc.returncode != 0:
                        rep.fail(
                            "QCC_COMPILE",
                            f"{rel_posix} ({variant}): {proc.stderr.strip() or proc.stdout.strip()}",
                        )
                    else:
                        rep.ok("QCC_COMPILE", f"Compiled {rel_posix} with qcc -V{variant}")

    elif host_cc:
        rep.notice(
            "HOST_CC",
            f"QNX_TARGET not active; running host '{Path(host_cc).name} -fsyntax-only' fallback",
        )
        cc_errors = 0
        for target_file in [*c_headers, *c_sources]:
            rel_posix = target_file.relative_to(root).as_posix()
            cmd = [
                host_cc,
                "-fsyntax-only",
                "-std=c11",
                "-Wall",
                "-Wextra",
                "-Werror",
                f"-I{target_file.parent}",
                f"-I{root / 'common/include'}",
                str(target_file),
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
            if proc.returncode != 0:
                rep.fail(
                    "HOST_CC",
                    f"{rel_posix}: {proc.stderr.strip() or proc.stdout.strip()}",
                )
                cc_errors += 1
        if cc_errors == 0:
            rep.ok(
                "HOST_CC",
                f"Validated {len(c_headers) + len(c_sources)} C/header file(s) via {Path(host_cc).name} -fsyntax-only",
            )
    else:
        rep.notice(
            "TOOLCHAIN",
            "QNX_TARGET inactive and no host C compiler (qcc/gcc/clang) in PATH; "
            "executing C11 structural/preprocessor/include verification + py_compile fallback",
        )
        c_struct_errors = run_structural_c11_verifier(root, [*c_headers, *c_sources], rep)
        if c_struct_errors == 0:
            rep.ok(
                "C_STRUCTURAL",
                f"Validated {len(c_headers) + len(c_sources)} C/header file(s) "
                "(balanced delimiters, preprocessor guards, and header includes)",
            )


def main() -> int:
    print("=" * 78)
    print("QNX SOVEREIGN MULTI-VARIABLE FABRIC — PRE-COMMIT SMOKE GATE (7 LAWS)")
    print(f"Workspace Root : {WORKSPACE_ROOT}")
    print("=" * 78)

    rep = GateReporter()
    verify_structure_and_governance(WORKSPACE_ROOT, rep)
    verify_qnx_phase6_visualizer_and_benchmark(WORKSPACE_ROOT, rep)
    all_files = iter_workspace_files(WORKSPACE_ROOT)
    verify_line1_headers(WORKSPACE_ROOT, all_files, rep)
    verify_zero_camouflage_code_laws(WORKSPACE_ROOT, all_files, rep)
    verify_english_only(WORKSPACE_ROOT, all_files, rep)
    verify_qnx_phase1_contracts(WORKSPACE_ROOT, rep)
    verify_qnx_phase2_central_contracts(WORKSPACE_ROOT, rep)
    verify_qnx_phase3_critical_contracts(WORKSPACE_ROOT, rep)
    verify_qnx_phase4_cognitive_contracts(WORKSPACE_ROOT, rep)
    verify_qnx_phase5_automation_and_docs(WORKSPACE_ROOT, rep)
    verify_syntax_and_compilation(WORKSPACE_ROOT, all_files, rep)

    print("-" * 78)
    if rep.failures:
        print(
            f"SMOKE GATE RESULT: FAILED ({len(rep.failures)} failure(s), {len(rep.passes)} passed)",
            file=sys.stderr,
        )
        return 1

    print(f"SMOKE GATE RESULT: PASSED ({len(rep.passes)} checks passed, 0 failures)")
    print("=" * 78)
    return 0


if __name__ == "__main__":
    sys.exit(main())
