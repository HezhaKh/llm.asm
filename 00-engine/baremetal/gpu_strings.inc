; ============================================================================
; gpu_strings.inc - Per-target GPU names for console, HUD, web UI and agent text
;
; Selected by the target's BAREMETAL_DEFINES (targets/*.mk). Use as db operands:
;     db `Bare-Metal `, GPU_CARD, ` LLM Online\r\n`,0
; The runtime HUD name/arch come from the PCI table (drivers/*/pci_ids.inc);
; these are the build's fixed strings and fallbacks.
; ============================================================================
%ifndef GPU_STRINGS_INC
%define GPU_STRINGS_INC

%ifdef X570E_OS
%define GPU_CARD     'RTX PRO 5000'
%define GPU_CHIP     'GB202'
%define GPU_ARCH     'Blackwell'
%define GPU_SM       'SM120'
%define GPU_COMPUTE  '0xCEC0'
%define GPU_PCI_ID   '10de:2bb3'
%elifdef GPU_TARGET_AD10X
%define GPU_CARD     'RTX 4090'
%define GPU_CHIP     'AD102'
%define GPU_ARCH     'Ada'
%define GPU_SM       'SM89'
%define GPU_COMPUTE  '0xC9C0'
%define GPU_PCI_ID   '10de:2684'
%else
%ifdef GPU_TARGET_RTX3080
%define GPU_CARD     'RTX 3080'
%define GPU_PCI_ID   '10de:2206/2216/220a'
%else
%define GPU_CARD     'RTX 3090'
%define GPU_PCI_ID   '10de:2204'
%endif
%define GPU_CHIP     'GA102'
%define GPU_ARCH     'Ampere'
%define GPU_SM       'SM86'
%define GPU_COMPUTE  '0xC7C0'
%endif

%endif
