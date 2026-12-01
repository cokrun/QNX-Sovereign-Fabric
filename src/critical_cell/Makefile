# src/critical_cell/Makefile
# QNX Sovereign Multi-Variable Fabric — Zone 1 Critical Cell Build Makefile
# Builds: ../../build/qnx/$(ARCH)/critical_cell

QCC         ?= qcc
PYTHON      ?= python
ARCH        ?= x86_64
ENABLE_HAM  ?= 0

ifeq ($(ARCH),x86_64)
    QCC_VARIANT ?= gcc_ntox86_64
else ifeq ($(ARCH),aarch64)
    QCC_VARIANT ?= gcc_ntoaarch64le
else
    $(error [FAIL_LOUD] Unsupported ARCH='$(ARCH)'. Expected 'x86_64' or 'aarch64')
endif

OUT_DIR     := ../../build/qnx/$(ARCH)
OBJ_DIR     := $(OUT_DIR)/obj/critical_cell
TARGET_BIN  := $(OUT_DIR)/critical_cell

CFLAGS      := -V$(QCC_VARIANT) \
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
               -I. \
               -I../../common/include

LDFLAGS     := -V$(QCC_VARIANT) -lm

ifeq ($(ENABLE_HAM),1)
    CFLAGS  += -DSOVEREIGN_ENABLE_HAM=1
    LDFLAGS += -lham
endif

OBJS        := $(OBJ_DIR)/main.o \
               $(OBJ_DIR)/controller.o \
               $(OBJ_DIR)/polarization.o

HEADERS     := controller.h \
               ../../common/include/sovereign_shm.h \
               ../../common/include/polarization.h

.PHONY: all x86_64 aarch64 check_qnx_env clean

all: check_qnx_env $(TARGET_BIN)

x86_64:
	@$(MAKE) --no-print-directory ARCH=x86_64 all

aarch64:
	@$(MAKE) --no-print-directory ARCH=aarch64 all

check_qnx_env:
ifndef QNX_TARGET
	$(error [FAIL_LOUD] QNX_TARGET is not set. Source QNX SDP 8.0 qnxsdp-env before building critical_cell)
endif

$(OBJ_DIR):
	mkdir -p $(OBJ_DIR)

$(OBJ_DIR)/main.o: main.c $(HEADERS) | $(OBJ_DIR)
	$(QCC) $(CFLAGS) -c main.c -o $@

$(OBJ_DIR)/controller.o: controller.c $(HEADERS) | $(OBJ_DIR)
	$(QCC) $(CFLAGS) -c controller.c -o $@

$(OBJ_DIR)/polarization.o: ../../common/src/polarization.c $(HEADERS) | $(OBJ_DIR)
	$(QCC) $(CFLAGS) -c ../../common/src/polarization.c -o $@

$(TARGET_BIN): $(OBJS)
	mkdir -p $(OUT_DIR)
	$(QCC) $(OBJS) $(LDFLAGS) -o $@

clean:
	rm -rf $(OBJ_DIR) $(TARGET_BIN)
