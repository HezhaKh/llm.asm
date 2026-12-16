; X570-E local chat, outbound only. The caller initializes wired DHCP.
; web_fetch(rdi = NUL-terminated URL) -> eax = 1 for a text excerpt, 0
; for an error. web_result is always a printable, NUL-terminated message.
; One GET, one public IPv4 address, no redirects or user/session metadata.
%define WEB_URL_CAP     400
%define WEB_HEADER_CAP  4096
%define WEB_WIRE_CAP    16384
%define WEB_RESULT_CAP  3000

web_fetch:
    push rbx
    push r12
    push r13
    push r14
    mov byte [web_result],0
    call web_url
    test eax,eax
    jz .out
    mov edi,eax
    call web_public_ip
    test eax,eax
    jz .blocked
    mov ebx,eax
    ; Host and path together are bounded by WEB_URL_CAP. The fixed
    ; headers add less than 160 bytes, well below tcpc_send's one MSS.
    lea rdi,[web_request]
    lea rsi,[web_get]
    call web_copy
    mov rsi,[web_path]
    call web_copy
    lea rsi,[web_host_header]
    call web_copy
    lea rsi,[web_host]
    call web_copy
    lea rsi,[web_headers]
    call web_copy
    lea rax,[web_request]
    sub rdi,rax
    mov r12d,edi
    mov dword [web_used],0
    ; Store only in-order bytes. TCP will retransmit a missing range.
    lea rax,[web_drop]
    mov [tcpc_place],rax
    mov [tcpc_skip],rax
    mov edi,ebx
    mov esi,80
    lea rdx,[web_consume]
    call tcpc_connect
    test eax,eax
    jz .io_error
    lea rdi,[web_request]
    mov esi,r12d
    call tcpc_send
    test eax,eax
    jz .io_error
    call net_now_ms
    lea r12,[rax+10000]
.wait:
    call tcpc_pump
    cmp eax,TCPC_PEER_FIN
    je .parse
    cmp eax,TCPC_EST
    jne .io_error
    cmp dword [web_used],WEB_WIRE_CAP
    jae .parse
    call net_now_ms
    cmp rax,r12
    jb .wait
.io_error:
    call tcpc_close
    lea rsi,[web_err_io]
    jmp .error
.parse:
    call tcpc_close
    call web_parse
    jmp .out
.blocked:
    lea rsi,[web_err_private]
.error:
    call web_error
.out:
%ifdef X570E_OS
    ; These are fixed status strings, never the returned page or URL.
    test eax,eax
    jz .done_trace
    lea rdi,[web_trace_ok]
    call trace_puts
.done_trace:
%endif
    pop r14
    pop r13
    pop r12
    pop rbx
    ret

web_drop:
    xor eax,eax
    ret

web_consume:
    mov edx,[web_used]
    mov ecx,WEB_WIRE_CAP
    sub ecx,edx
    cmp ecx,esi
    cmova ecx,esi
    add [web_used],ecx
    mov rsi,rdi
    lea rdi,[web_wire]
    add rdi,rdx
    rep movsb
    mov eax,1
    ret

; Copy a known bounded string. Leave RDI on the trailing NUL.
web_copy:
    lodsb
    stosb
    test al,al
    jnz web_copy
    dec rdi
    ret
web_error:
%ifdef X570E_OS
    mov rdi,rsi                          ; only a fixed web_err_* label
    call trace_puts
    lea rdi,[web_trace_lf]
    call trace_puts
%endif
    lea rdi,[web_result]
    call web_copy
    xor eax,eax
    ret

; Match a literal RSI at RDI. Advance RDI past the prefix on success, ZF=1.
web_prefix:
    lodsb
    test al,al
    jz .end
    scasb
    je web_prefix
.end:
    ret

; Accept http://host[/path]. No credentials, ports, query, escapes, fragments,
; backslashes or whitespace. Validate the full URL before sending even DNS.
web_url:
    xor ecx,ecx
.length:
    cmp ecx,WEB_URL_CAP
    ja .bad
    cmp byte [rdi+rcx],0
    je .scheme
    inc ecx
    jmp .length
.scheme:
    lea rsi,[web_scheme]
    call web_prefix
    jne .bad
    lea rsi,[web_host]
    xor ecx,ecx                         ; host length
    xor edx,edx                         ; label length
    xor r8d,r8d                         ; dot count
    xor r9d,r9d                         ; any letter or dash
    mov r10,rsi                         ; start of final label
.host:
    mov al,[rdi]
    test al,al
    je .end_host
    cmp al,'/'
    je .end_host
    cmp ecx,253
    jae .bad
    cmp al,'.'
    je .dot
    inc edx
    cmp edx,63
    ja .bad
    cmp al,'0'
    jb .name
    cmp al,'9'
    jbe .put
.name:
    mov r9d,1
    cmp al,'-'
    jne .letter
    cmp edx,1
    je .bad
    jmp .put
.letter:
    or al,32
    cmp al,'a'
    jb .bad
    cmp al,'z'
    ja .bad
    jmp .put
.dot:
    test edx,edx
    jz .bad
    cmp byte [rsi-1],'-'
    je .bad
    xor edx,edx
    inc r8d
    lea r10,[rsi+1]
.put:
    mov [rsi],al
    inc rsi
    inc rdi
    inc ecx
    jmp .host
.end_host:
    test edx,edx
    jz .bad
    test r8d,r8d
    jz .bad
    cmp byte [rsi-1],'-'
    je .bad
    mov byte [rsi],0
    lea rsi,[web_slash]
    test al,al
    jz .path
    mov rsi,rdi
    cmp byte [rsi+1],'/'
    je .bad
.path:
    mov [web_path],rsi
.next:
    lodsb
    test al,al
    je .resolve
    cmp al,'/'
    je .next
    cmp al,'-'
    je .next
    cmp al,'_'
    je .next
    cmp al,'.'
    je .next
    cmp al,'~'
    je .next
    cmp al,'0'
    jb .bad
    cmp al,'9'
    jbe .next
    or al,32
    cmp al,'a'
    jb .bad
    cmp al,'z'
    jbe .next
.bad:
    lea rsi,[web_err_url]
    jmp web_error
.resolve:
    lea rdi,[web_host]
    test r9d,r9d
    jz .numeric
    ; Disallow ambiguous numeric host syntax as well as single-label names.
    cmp byte [r10],'a'
    jb .bad
    call dns_resolve
    test eax,eax
    jnz .done
    lea rsi,[web_err_dns]
%ifdef X570E_OS
    cmp qword [dns_detail],0
    cmovne rsi,[dns_detail]
%endif
    jmp web_error
.numeric:
    call web_parse_ipv4
    test eax,eax
    jz .bad
.done:
    ret

; Strict four-octet IPv4 literal. Shared by URLs and the local DNS command.
; Input RDI = ASCIIZ. Return wire-order EAX or zero.
web_parse_ipv4:
    xor eax,eax
    mov r9d,4
.octet:
    xor edx,edx
    xor ecx,ecx
.digit:
    movzx r8d,byte [rdi]
    inc rdi
    cmp r8d,'.'
    je .pack
    test r8d,r8d
    jz .pack
    cmp r8d,'0'
    jb .bad
    cmp r8d,'9'
    ja .bad
    test ecx,ecx
    jz .first
    test edx,edx
    jz .bad                             ; no leading zeroes
.first:
    inc ecx
    imul edx,edx,10
    lea edx,[rdx+r8-'0']
    cmp edx,255
    ja .bad
    jmp .digit
.pack:
    test ecx,ecx
    jz .bad
    shl eax,8
    or eax,edx
    dec r9d
    test r8d,r8d
    jz .end
    test r9d,r9d
    jz .bad
    jmp .octet
.end:
    test r9d,r9d
    jnz .bad
    bswap eax
    ret
.bad:
    xor eax,eax
    ret

; EDI = IPv4 in wire order, from either a literal or the DNS A record.
; Block local subnet, gateway and special-use address ranges before TCP.
web_public_ip:
    cmp edi,[net_gw]
    je .no
    mov eax,edi
    xor eax,[net_ip]
    test eax,[net_mask]
    jz .no
    mov eax,edi
    bswap eax
    mov edx,eax
    shr edx,24
    jz .no
    cmp edx,10
    je .no
    cmp edx,127
    je .no
    cmp edx,224
    jae .no
    mov edx,eax
    and edx,0xffc00000
    cmp edx,0x64400000                  ; 100.64/10
    je .no
    mov edx,eax
    and edx,0xfff00000
    cmp edx,0xac100000                  ; 172.16/12
    je .no
    mov edx,eax
    and edx,0xfffe0000
    cmp edx,0xc6120000                  ; 198.18/15
    je .no
    mov edx,eax
    shr edx,16
    cmp edx,0xa9fe                      ; 169.254/16
    je .no
    cmp edx,0xc0a8                      ; 192.168/16
    je .no
    shr eax,8
    cmp eax,0xc00000                    ; 192.0.0/24
    je .no
    cmp eax,0xc00002                    ; TEST-NET-1
    je .no
    cmp eax,0xc05863                    ; deprecated 6to4 relay anycast
    je .no
    cmp eax,0xc63364                    ; TEST-NET-2
    je .no
    cmp eax,0xcb0071                    ; TEST-NET-3
    je .no
    mov eax,edi
    ret
.no:
    xor eax,eax
    ret

; Parse only bounded HTTP/1.x responses. The client asks for HTTP/1.0,
; identity encoding and connection close. No redirect or decoder recursion.
web_parse:
    lea r12,[web_wire]
    mov eax,[web_used]
    cmp eax,16
    jb .invalid
    lea rbx,[r12+rax]                   ; wire end
    lea r13,[r12+WEB_HEADER_CAP]
    cmp r13,rbx
    cmova r13,rbx                       ; header end limit
    cmp dword [r12],'HTTP'
    jne .invalid
    cmp dword [r12+4],'/1.0'
    je .status
    cmp dword [r12+4],'/1.1'
    jne .invalid
.status:
    cmp dword [r12+8],' 200'
    jne .status_error
    cmp byte [r12+12],' '
    jne .invalid
    mov r14d,-1                         ; Content-Length if supplied
    xor r10d,r10d                       ; media type, 1 = plain, 2 = HTML
    mov rdi,r12
    call web_line
    jc .invalid
.header:
    mov r12,rdi
    call web_line
    jc .invalid
    cmp byte [r12],0
    je .body
    mov r9,rdi                          ; next line
    ; Require a real field name, no obsolete folded lines or whitespace
    ; before the colon. web_line guarantees a NUL before the next header.
    mov rdi,r12
.field:
    mov al,[rdi]
    inc rdi
    cmp al,':'
    je .value
    cmp al,'-'
    je .field
    cmp al,'0'
    jb .invalid
    cmp al,'9'
    jbe .field
    cmp al,'a'
    jb .invalid
    cmp al,'z'
    ja .invalid
    jmp .field
.value:
    call web_spaces
    mov r8,rdi
    mov rdi,r12
    lea rsi,[web_te]
    call web_prefix
    je .unsupported
    mov rdi,r12
    lea rsi,[web_ce]
    call web_prefix
    je .unsupported
    mov rdi,r12
    lea rsi,[web_ct]
    call web_prefix
    je .type
    mov rdi,r12
    lea rsi,[web_cl]
    call web_prefix
    jne .next
    cmp r14d,-1
    jne .invalid
    xor r14d,r14d
    mov rdi,r8
.number:
    movzx eax,byte [rdi]
    sub eax,'0'
    cmp eax,9
    ja .number_end
    cmp r14d,214748363
    ja .invalid
    imul r14d,r14d,10
    add r14d,eax
    inc rdi
    jmp .number
.number_end:
    cmp rdi,r8
    je .invalid
    call web_spaces
    cmp byte [rdi],0
    jne .invalid
    jmp .next
.type:
    test r10d,r10d
    jnz .invalid
    mov r10d,1
    mov rdi,r8
    lea rsi,[web_plain]
    call web_prefix
    je .params
    mov rdi,r8
    lea rsi,[web_json]
    call web_prefix
    je .params
    mov r10d,2
    mov rdi,r8
    lea rsi,[web_html]
    call web_prefix
    jne .unsupported
.params:
    call web_spaces
    cmp byte [rdi],';'
    je .next
    cmp byte [rdi],0
    jne .unsupported
.next:
    mov rdi,r9
    jmp .header
.body:
    test r10d,r10d
    jz .unsupported
    cmp rdi,rbx
    jae .invalid
    mov rsi,rdi
    mov rax,rbx
    sub rax,rdi
    xor r9d,r9d                         ; truncated excerpt
    cmp r14d,-1
    je .check_cap
    cmp eax,r14d
    ja .invalid
    je .render
    cmp dword [web_used],WEB_WIRE_CAP
    jb .invalid                         ; early FIN
.check_cap:
    cmp dword [web_used],WEB_WIRE_CAP
    sete r9b
.render:
    mov r12,rsi
    lea rdi,[web_result]
    lea rsi,[web_intro]
    call web_copy
    lea rsi,[web_host]
    call web_copy
    lea rsi,[web_eol]
    call web_copy
    mov rsi,r12
    mov r12,rdi
    lea r13,[web_result+WEB_RESULT_CAP-16]
    ; Return visible ASCII only. HTML tags become whitespace. Nothing
    ; in the response reaches the command dispatcher or the app loader.
    xor edx,edx                         ; inside an HTML tag
    xor ecx,ecx                         ; whitespace pending
.char:
    cmp rsi,rbx
    jae .done
    cmp rdi,r13
    jae .clip
    lodsb
    cmp r10d,2
    jne .text
    cmp al,'<'
    je .tag
    test edx,edx
    jz .text
    cmp al,'>'
    jne .char
    xor edx,edx
    jmp .char
.tag:
    mov edx,1
    mov ecx,1
    jmp .char
.text:
    cmp al,32
    jbe .space
    cmp al,126
    jbe .emit
    mov al,'?'
.emit:
    test ecx,ecx
    jz .put
    xor ecx,ecx
    cmp rdi,r12
    je .put
    mov byte [rdi],' '
    inc rdi
.put:
    stosb
    jmp .char
.space:
    mov ecx,1
    jmp .char
.clip:
    mov r9d,1
.done:
    cmp rdi,r12
    je .invalid
    mov byte [rdi],0
    test r9d,r9d
    jz .ok
    lea rsi,[web_clipped]
    call web_copy
.ok:
    mov eax,1
    ret
.status_error:
    lea rsi,[web_err_status]
    jmp web_error
.unsupported:
    lea rsi,[web_err_format]
    jmp web_error
.invalid:
    lea rsi,[web_err_reply]
    jmp web_error

web_spaces:
    cmp byte [rdi],' '
    jne .done
    inc rdi
    jmp web_spaces
.done:
    ret

; Lowercase and terminate one ASCII header line, checking every access.
; CF=1 on malformed input, else RDI points just beyond CRLF.
web_line:
    cmp rdi,r13
    jae .bad
    mov al,[rdi]
    cmp al,13
    je .cr
    cmp al,9
    jne .check
    mov al,' '
.check:
    cmp al,32
    jb .bad
    cmp al,126
    ja .bad
    cmp al,'A'
    jb .store
    cmp al,'Z'
    ja .store
    or al,32
.store:
    stosb
    jmp web_line
.cr:
    mov byte [rdi],0
    inc rdi
    cmp rdi,r13
    jae .bad
    cmp byte [rdi],10
    jne .bad
    inc rdi
    clc
    ret
.bad:
    stc
    ret

%macro WEB_DATA 0
%ifdef X570E_OS
web_trace_ok: db 'Public HTTP: 200 text response.',10,0
web_trace_lf: db 10,0
%endif
web_scheme: db 'http://',0
web_slash: db '/',0
web_get: db 'GET ',0
web_host_header: db ' HTTP/1.0',13,10,'Host: ',0
web_headers: db 13,10,'Accept: text/plain, text/html, application/json',13,10
    db 'Accept-Encoding: identity',13,10,'Connection: close',13,10,13,10,0
web_ct: db 'content-type:',0
web_cl: db 'content-length:',0
web_ce: db 'content-encoding:',0
web_te: db 'transfer-encoding:',0
web_plain: db 'text/plain',0
web_html: db 'text/html',0
web_json: db 'application/json',0
web_intro: db 'HTTP 200 | Unverified text from ',0
web_eol: db 10,0
web_clipped: db ' [truncated]',0
web_err_url: db 'Use http://host/path only (400 characters max). No HTTPS, ports, credentials or queries.',0
web_err_dns: db 'DNS lookup failed.',0
web_err_private: db 'Only public IPv4 destinations outside this network are allowed.',0
web_err_io: db 'HTTP connection failed, timed out or was reset.',0
web_err_status: db 'The site did not return HTTP 200. Redirects are disabled.',0
web_err_format: db 'Expected unencoded plain text, HTML or JSON. Chunked transfers are unsupported.',0
web_err_reply: db 'Invalid, empty or incomplete HTTP response.',0
%endmacro

%macro WEB_BSS 0
web_path: resq 1
web_used: resd 1
web_host: resb 254
web_request: resb WEB_URL_CAP+160
web_wire: resb WEB_WIRE_CAP
web_result: resb WEB_RESULT_CAP
%endmacro
