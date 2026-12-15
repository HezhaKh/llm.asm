; Linux host stub for the M5 UEFI chat. Each stdin byte is one keystroke.
; NUL / EOF mean no key. Console text goes to stdout.
bits 64
default rel
global _start
%define CHAT_TEST
%define FILES_CAP 2048
%define X570E_SMALL_NAME 'Qwen3.5-0.8B'
%define X570E_LARGE_NAME 'Qwen3.5-35B'
%define EH_VRAM_VA 0x2000000000
%define HTTP_MSG_TEXT_CAP 16384
%define HTTP_GEN_BUF_CAP 32768
%define HREQ_MSGS_PTR 0
%define HREQ_MSG_COUNT 8
%define HREQ_MAX_TOKENS 16
%define HREQ_STREAM_CB 24
%define HREQ_CB_CTX 32
%define HSTAT_PROMPT_TOKS 0
%define HSTAT_COMP_TOKS 8
%define HSTAT_TPS10 16
%define HSTAT_FINISH 24
%define CON_IN_READ_KEY 8
%define SCAN_ESC 0x17
%define M3_SERVE_S 2
%define M3_WD_SERVE 0x4d330002

section .text
%include "x570e/chat.inc"
_start:
    mov byte [lg_live],1
    cmp qword [rsp],1
    je .go
    mov rax,[rsp+16]
    cmp byte [rax],'d'
    setne [lg_live]
    cmp byte [rax],'l'
    sete [x570e_large]
    cmp byte [rax],'g'
    sete [desk_active]
    sete [desk_3080]
    sete [desk_on_3080]
.go:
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

; Host doubles only. The real file and GOP implementations have separate tests.
desk_start:
desk_clear:
desk_scroll:
desk_panel:
desk_stop:
app_pump:
app_key:
app_redraw:
    ret
desk_write:
    jmp puts.con
app_stop:
    mov byte [app_running],0
    mov byte [app_focus],0
    ret
app_load:
    mov byte [app_running],1
    mov eax,1
    ret
files_volumes:
    lea rsi,[volumes]
    jmp copy_result
files_list:
    lea rsi,[listing]
    jmp copy_result
files_read:
    mov rsi,rdi                         ; return the requested path as file data
copy_result:
    lea rdi,[files_text]
.next:
    lodsb
    stosb
    test al,al
    jnz .next
    mov byte [files_ok],1
    ret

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
    movzx edx,byte [key+2]
    cmp edx,0xf1                        ; byte F1..F4 -> UEFI key 11..14
    jb .ascii
    sub edx,0xf1-11
    mov [key],edx
    jmp .ok
.ascii:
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

; Send the actual M5 input to the host test as binary records on stderr.
; Counts, effort, roles and lengths are little-endian qwords.
record:
    mov eax,1
    mov edi,2
    syscall
    cmp rax,rdx
    jne bad
    ret

m3_http_generate:
    cmp qword [rdi+16],2048
    jne bad
    mov qword [rsi+24],0
    mov r8,[rdi]
    mov r9,[rdi+8]
    cmp r9,2
    jb bad
    cmp r9,64
    ja bad
    lea rsi,[rdi+8]
    mov edx,8
    call record
    lea rsi,[http_gen_req+40]
    call record
.msg:
    mov rsi,r8
    mov edx,8
    call record
    lea rsi,[r8+16]
    call record
    mov rsi,[r8+8]
    mov rdx,[r8+16]
    cmp rdx,CHAT_CONTEXT
    ja bad
    call record
    add r8,24
    dec r9
    jnz .msg
    mov [latest],r8
    cmp qword [http_gen_req+40],0
    je .answer
    mov edi,128
    mov esi,256
    call [http_gen_req+56]
    test eax,eax
    jz .abort
.answer:
    mov rax,[latest]
    mov rsi,[rax-8]
    mov rdi,[rax-16]
    cmp byte [rdi],'!'
    je .fault
    cmp byte [rdi],'+'
    jne .send
    lea rdi,[long_text]
    mov esi,CHAT_REPLY_CAP+1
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
eh_vram_va_cur: dq EH_VRAM_VA+0x40000000
eh_vram_base: dq 0
volumes: db '0: boot USB',10,'1: USB volume',10,0
listing: db 'QWEN.GGU',10,'notes.txt',10,0
app_error: db 'test app error',0
con_in: dq input
input: dq 0,0
tail: db 27,'!',10
long_text: times CHAT_REPLY_CAP+1 db 'A'
section .bss
X570E_CHAT_BSS
files_text: resb FILES_CAP+1
files_ok: resb 1
desk_active: resb 1
desk_tab: resb 1
desk_3080: resb 1
desk_on_3080: resb 1
app_running: resb 1
app_focus: resb 1
x570e_large: resb 1
latest: resq 1
key: resd 1
ticks: resd 1
eh_wd_code: resd 1
lg_live: resb 1
m3_dead: resb 1
m3_why: resb 1
http_gen_len: resd 1
http_gen_req: resq 8
http_gen_stats: resq 4
http_msgs: resb 64*24
http_msg_text_buf: resb HTTP_MSG_TEXT_CAP
http_gen_buf: resb HTTP_GEN_BUF_CAP
