# Makefile
# QNX Sovereign Multi-Variable Fabric — Root Build & Verification Makefile
# Target Platform: QNX SDP 8.0 (qcc: gcc_ntox86_64 and gcc_ntoaarch64le)

QCC        ?= qcc
AR         ?= nto$(ARCH)-ar
PYTHON     ?= python
ARCH       ?= x86_64
BUILD_ROOT := build/qnx

ifeq ($(ARCH),x86_64)
    QCC_VARIANT := gcc_ntox86_64
    QCC_AR      := ntox86_64-ar
else ifeq ($(ARCH),aarch64)
    QCC_VARIANT := gcc_ntoaarch64le
    QCC_AR      := ntoaarch64-ar
else
    $(error [FAIL_LOUD] Unsupported ARCH='$(ARCH)'. Expected 'x86_64' or 'aarch64')
endif

CFLAGS_COMMON := -V$(QCC_VARIANT) \
                 -std=gnu11 \
                 -O2 \
                 -Wall \
                 -Wextra \
                 -Werror \
                 -Wshadow \
                 -Wpointer-arith \
                 -Wstrict-prototypes \
                 -D_QNX_SOURCE \
                 -D_POSIX_C_SOURCE=200809L \
                 -Icommon/include

LDFLAGS_COMMON := -V$(QCC_VARIANT) -lm -lham

OUT_DIR        := $(BUILD_ROOT)/$(ARCH)
COMMON_OBJ     := $(OUT_DIR)/common/polarization.o
COMMON_LIB     := $(OUT_DIR)/libsovereign_common.a

CENTRAL_MK     := src/central/Makefile
CRITICAL_MK    := src/critical_cell/Makefile

.PHONY: all x86_64 aarch64 check_qnx_env common subprojects verify clean help

all: $(ARCH)

x86_64:
	@$(MAKE) --no-print-directory ARCH=x86_64 common subprojects

aarch64:
	@$(MAKE) --no-print-directory ARCH=aarch64 common subprojects

check_qnx_env:
ifndef QNX_TARGET
	$(error [FAIL_LOUD] QNX_TARGET is not set. Source qnxsdp-env.bat or qnxsdp-env.sh from QNX SDP 8.0 before building target binaries)
endif

common: check_qnx_env $(COMMON_LIB)

$(OUT_DIR)/common/polarization.o: common/src/polarization.c common/include/polarization.h common/include/sovereign_shm.h
	mkdir -p $(OUT_DIR)/common
	$(QCC) $(CFLAGS_COMMON) -c common/src/polarization.c -o $@

$(COMMON_LIB): $(COMMON_OBJ)
	$(QCC_AR) rcs $@ $^

subprojects: common
	$(MAKE) --no-print-directory -C src/central ARCH=$(ARCH) QCC=$(QCC) QCC_VARIANT=$(QCC_VARIANT)
	$(MAKE) --no-print-directory -C src/critical_cell ARCH=$(ARCH) QCC=$(QCC) QCC_VARIANT=$(QCC_VARIANT)

verify:
	$(PYTHON) scripts/smoke_gate.py

clean:
	rm -rf build

help:
	@echo "QNX Sovereign Multi-Variable Fabric — Build Targets:"
	@echo "  make x86_64   - Cross-compile QNX SDP 8.0 artifacts for QEMU x86_64 (gcc_ntox86_64)"
	@echo "  make aarch64  - Cross-compile QNX SDP 8.0 artifacts for QEMU/RPi5 aarch64 (gcc_ntoaarch64le)"
	@echo "  make verify   - Run Zero-Camouflage Pre-Commit Smoke Gate (scripts/smoke_gate.py)"
	@echo "  make clean    - Remove build/ directory"
