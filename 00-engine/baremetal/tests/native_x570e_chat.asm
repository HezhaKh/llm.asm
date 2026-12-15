; Linux host stub for the M5 UEFI chat. Each stdin byte is one keystroke.
; NUL / EOF mean no key. Console text goes to stdout.
bits 64
default rel
global _start
%define HTTP_MSG_TEXT_CAP 16384
%define HTTP_GEN_BUF_CAP 32768
%define HREQ_MSGS_PTR 0
%define HREQ_MSG_COUNT 8
%define HREQ_MAX_TOKENS 16
%define HREQ_STREAM_CB 24
%define HREQ_CB_CTX 32
%define HSTAT_FINISH 24
%define CON_IN_READ_KEY 8
%define SCAN_ESC 0x17
%define M3_SERVE_S 2
%define M3_WD_SERVE 0x4d330002

section .text
%include "x570e/chat.inc"
_start:
    cmp qword [rsp],1
    sete [lg_live]                      ; extra argument simulates a dark console
    call x570e_chat
    movzx edi,byte [m3_why]
    test eax,eax
    jz exit
    xor edi,edi
    jmp exit
bad:
    mov edi,90
exit:
    mov eax,60
    syscall

puts:
    jmp bad                             ; chat should never fill the replay log
.con:
    mov rsi,rdi
    xor edx,edx
.len:
    cmp byte [rsi+rdx],0
    je .write
    inc edx
    jmp .len
.write:
    mov eax,1
    mov edi,1
    syscall
    ret

efi_call:
    xor eax,eax
    xor edi,edi
    mov dword [rsi],0
    add rsi,2
    mov edx,1
    syscall
    mov rax,0x8000000000000006
    cmp byte [key+2],0
    je .done
    cmp byte [key+2],27
    jne .ok
    mov dword [key],SCAN_ESC
.ok:
    xor eax,eax
.done:
    ret

m3_wd:
    cmp edi,M3_WD_SERVE
    jne bad
    mov dword [ticks],100
    ret
stall_ms:
    cmp edi,10
    jne bad
    dec dword [ticks]
    js bad
    ret

; Check the real M5 request layout, then echo the prompt and stream
; a second chunk containing a control character.
m3_http_generate:
    cmp qword [rdi+8],1
    jne bad
    cmp qword [rdi+16],256
    jne bad
    mov rax,[rdi]
    cmp qword [rax],1
    jne bad
    mov qword [rsi+24],0
    mov rsi,[rax+16]
    mov rdi,[rax+8]
    cmp byte [rdi],'!'
    je .fault
    cmp byte [rdi],'+'
    jne .send
    lea rdi,[long_text]
    mov esi,4097
.send:
    call [http_gen_req+24]
    test eax,eax
    jz .abort
    lea rdi,[tail]
    mov esi,3
    call [http_gen_req+24]
    test eax,eax
    jnz .done
.abort:
    mov qword [http_gen_stats+24],2
.done:
    xor eax,eax
    ret
.fault:
    mov byte [m3_dead],1
    ret

section .data
X570E_CHAT_DATA
con_in: dq input
input: dq 0,0
tail: db 27,'!',10
long_text: times 4097 db 'A'
section .bss
key: resd 1
ticks: resd 1
eh_wd_code: resd 1
lg_live: resb 1
m3_dead: resb 1
m3_why: resb 1
http_gen_len: resd 1
http_gen_req: resq 8
http_gen_stats: resq 4
http_msgs: resq 3
http_msg_text_buf: resb HTTP_MSG_TEXT_CAP
http_gen_buf: resb HTTP_GEN_BUF_CAP
