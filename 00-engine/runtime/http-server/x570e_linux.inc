; Local SSD build only. A rendered prompt includes markers added by the
; server. The engine must reserve up to one token per input byte BEFORE
; checking the actual encoded count against the native sequence length.
%ifndef X570E_CONTEXT
%define X570E_CONTEXT 262144
%define X570E_BODY (1024*1024)
%define X570E_PROMPT (X570E_BODY+65536)
%endif
