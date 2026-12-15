; One outstanding DNS A/IN request on the desktop's existing IPv4 stack.
; No listener, search domains, caching, EDNS, or resolver outside the lease.
; The HTTP caller applies its public-address policy to the returned address.

%define DNS_WAIT_MS 1500
%define DNS_TRIES   2

; RDI = NUL-terminated ASCII hostname. EAX = IPv4 in wire order, or zero.
dns_resolve:
    cmp byte [dns_waiting],0
    jne .unavailable
    cmp byte [net_up],1
    jne .unavailable
    cmp byte [net_dhcp_ok],1
    jne .unavailable
    cmp dword [net_ip],0
    je .unavailable
    ; Private LAN resolvers are common. Never query self, loopback, a
    ; multicast address, or the subnet broadcast address.
    mov eax,[dns_server]
    test al,al
    jz .unavailable
    cmp al,127
    je .unavailable
    cmp al,224
    jae .unavailable
    cmp eax,[net_ip]
    je .unavailable
    mov ecx,[net_mask]
    not ecx
    or ecx,[net_ip]
    cmp eax,ecx
    je .unavailable
    call dns_build
    test eax,eax
    jz .unavailable
    push rbx
    push r12
    mov dword [dns_answer],0
    ; Use independent random bits for the transaction ID and local port.
    mov eax,1
    cpuid
    bt ecx,30
    jnc .done
    mov ecx,10
.random:
    rdrand eax
    jc .ready
    pause
    loop .random
    jmp .done
.ready:
    mov [dns_query],ax
    shr eax,16
    or ax,0xc000
    mov [dns_port],ax
    mov ebx,DNS_TRIES
    mov byte [dns_waiting],1
.send:
    mov edi,[dns_server]
    movzx esi,word [dns_port]
    mov edx,53
    lea rcx,[dns_query]
    mov r8d,[dns_length]
    xor r9d,r9d
    call net_udp_send
    test eax,eax
    jz .done
    call net_now_ms
    mov r12,rax
.wait:
    call net_poll_rx_only
    cmp byte [dns_waiting],0
    je .done
    call net_now_ms
    sub rax,r12
    pause
    cmp rax,DNS_WAIT_MS
    jb .wait
    dec ebx
    jnz .send
.done:
    mov byte [dns_waiting],0
    mov eax,[dns_answer]
    pop r12
    pop rbx
    ret
.unavailable:
    xor eax,eax
    ret

; Translate a dotted hostname into a lowercase, uncompressed wire question.
; Max 253 input bytes + length octet + terminal root label = 255 wire bytes.
dns_build:
    test rdi,rdi
    jz .bad
    mov rdx,rdi
    lea rdi,[dns_query]
    lea rsi,[dns_header]
    mov ecx,3
    rep movsd
    xor r10d,r10d                       ; dots
.label:
    mov r8,rdi
    mov byte [r8],0
    inc rdi
    xor r9d,r9d                         ; require a letter in the final label
.next:
    mov al,[rdx+rcx]
    test al,al
    jz .end
    cmp ecx,253
    jae .bad
    inc ecx
    cmp al,'.'
    je .end
    cmp byte [r8],63
    jae .bad
    cmp al,'-'
    jne .alnum
    cmp byte [r8],0
    je .bad
    jmp .write
.alnum:
    cmp al,'0'
    jb .bad
    cmp al,'9'
    jbe .write
    or al,32
    cmp al,'a'
    jb .bad
    cmp al,'z'
    ja .bad
    mov r9d,1
.write:
    inc byte [r8]
    stosb
    jmp .next
.end:
    cmp byte [r8],0
    je .bad
    cmp byte [rdi-1],'-'
    je .bad
    test al,al
    jz .finish
    inc r10d
    jmp .label
.finish:
    test r10d,r10d
    jz .bad
    test r9d,r9d
    jz .bad
    stosb
    mov eax,0x01000100                   ; QTYPE A, QCLASS IN
    stosd
    lea rax,[dns_query]
    sub rdi,rax
    mov [dns_length],edi
    mov eax,1
    ret
.bad:
    xor eax,eax
    ret

; From net_udp_rx after UDP framing and source port 53 validation.
; EDI/ESI = src/dst IP, RDX = datagram, ECX = IPv4 payload length,
; EAX = UDP length, R9D = local port. Ignore all unmatched datagrams.
dns_rx:
    cmp byte [dns_waiting],1
    jne .ret
    cmp edi,[dns_server]
    jne .ret
    cmp esi,[net_ip]
    jne .ret
    cmp r9w,[dns_port]
    jne .ret
    cmp eax,ecx
    jne .ret
    cmp eax,8+12
    jb .ret
    cmp eax,8+512
    ja .ret
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    lea r12,[rdx+8]                     ; DNS header
    lea r13,[rdx+rax]                   ; packet end, exclusive
    cmp word [rdx+6],0                   ; UDP checksum optional on IPv4
    je .header
    mov r8d,eax
    mov rcx,rdx
    mov edx,IP_PROTO_UDP
    call net_pseudo_cksum
    test ax,ax
    jnz .drop
.header:
    mov ax,[dns_query]
    cmp [r12],ax
    jne .drop
    mov al,[r12+2]
    and al,0xfa                         ; QR=1, standard opcode, not truncated
    cmp al,0x80
    jne .drop
    test byte [r12+3],0x40              ; reserved Z bit
    jnz .drop
    cmp word [r12+4],0x0100             ; exactly one question
    jne .drop
    lea rsi,[r12+12]
    lea rdi,[dns_wanted]
    call dns_name
    mov [dns_wanted_len],eax
    add eax,16
    cmp eax,[dns_length]
    jne .drop
    lea r14,[rsi+4]
    cmp r14,r13
    ja .drop
    cmp dword [rsi],0x01000100
    jne .drop
    lea rsi,[dns_wanted]
    lea rdi,[dns_query+12]
    mov ecx,[dns_wanted_len]
    repe cmpsb
    jne .drop
    test byte [r12+3],15                ; RCODE
    jnz .negative
    mov r15d,8                          ; at most eight in-packet CNAME links
.search:
    movzx ebx,word [r12+6]              ; answer section only
    rol bx,8
    test ebx,ebx
    jz .negative
    cmp ebx,32
    ja .drop
    mov rsi,r14
.record:
    lea rdi,[dns_owner]
    call dns_name
    test eax,eax
    jz .drop
    lea rbp,[rsi+10]                    ; TYPE, CLASS, TTL, RDLENGTH
    cmp rbp,r13
    ja .drop
    movzx edx,word [rsi+8]
    rol dx,8
    add rbp,rdx
    cmp rbp,r13
    ja .drop
    cmp word [rsi+2],0x0100
    jne .next
    cmp eax,[dns_wanted_len]
    jne .next
    push rsi
    mov ecx,eax
    lea rdi,[dns_wanted]
    lea rsi,[dns_owner]
    repe cmpsb
    pop rsi
    jne .next
    cmp word [rsi],0x0500               ; CNAME: rescan for this exact target
    je .alias
    cmp word [rsi],0x0100               ; A
    jne .next
    cmp edx,4
    jne .drop
    mov eax,[rsi+10]
    jmp .complete
.alias:
    dec r15d
    js .drop
    add rsi,10
    lea rdi,[dns_wanted]
    call dns_name
    cmp eax,1
    jbe .drop
    cmp rsi,rbp
    jne .drop
    mov [dns_wanted_len],eax
    jmp .search
.next:
    mov rsi,rbp
    dec ebx
    jnz .record
.negative:
    xor eax,eax
.complete:
    mov [dns_answer],eax
    mov byte [dns_waiting],0
.drop:
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
.ret:
    ret

; Decode one label sequence, preserving its length octets. Each pointer
; refers strictly backwards and reduces the readable prefix of the packet.
; R12..R13 = packet, RSI = cursor (advanced), RDI = 255-byte output.
; EAX = decoded size including root, zero on a malformed name.
dns_name:
    mov r11,rdi
    lea rdx,[rdi+255]
    xor r8d,r8d                         ; resume after the first pointer
    mov r9,r13
    mov r10d,16
.label:
    cmp rsi,r9
    jae .bad
    movzx eax,byte [rsi]
    inc rsi
    cmp al,63
    ja .ptr
    lea rcx,[rsi+rax]
    cmp rcx,r9
    ja .bad
    lea rcx,[rdi+rax]
    cmp rcx,rdx
    jae .bad
    stosb
    mov ecx,eax
    jrcxz .end
.char:
    lodsb
    cmp al,'A'
    jb .copy
    cmp al,'Z'
    ja .copy
    or al,32
.copy:
    stosb
    dec ecx
    jnz .char
    jmp .label
.ptr:
    cmp al,0xc0
    jb .bad
    cmp rsi,r9
    jae .bad
    dec r10d
    js .bad
    lea rcx,[rsi+1]
    test r8,r8
    cmovz r8,rcx
    lea r9,[rsi-1]
    movzx eax,word [r9]
    rol ax,8
    and eax,0x3fff
    cmp eax,12
    jb .bad
    lea rsi,[r12+rax]
    cmp rsi,r9
    jae .bad
    jmp .label
.end:
    test r8,r8
    cmovnz rsi,r8
    mov eax,edi
    sub eax,r11d
    ret
.bad:
    xor eax,eax
    ret

%macro DNS_DATA 0
dns_header: dw 0,1,0x0100,0,0,0         ; RD, one question
%endmacro

%macro DNS_BSS 0
dns_server:     resd 1
dns_offer:      resd 1
dns_option:     resd 1
dns_answer:     resd 1
dns_length:     resd 1
dns_wanted_len: resd 1
dns_port:       resw 1
dns_waiting:    resb 1
dns_query:      resb 12+255+4
dns_wanted:     resb 255
dns_owner:      resb 255
%endmacro
