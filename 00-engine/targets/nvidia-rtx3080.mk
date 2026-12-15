# Experimental UEFI profile for desktop GA102 RTX 3080 (10 or 12 GiB).
# Use only the 3080 for compute even when other NVIDIA cards are present.
include $(dir $(lastword $(MAKEFILE_LIST)))nvidia-ga10x.mk
TARGET_NAME := nvidia-rtx3080
BAREMETAL_DEFINES += -DGPU_TARGET_RTX3080
