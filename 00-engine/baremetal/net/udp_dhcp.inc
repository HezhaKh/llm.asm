; ============================================================================
; net/udp_dhcp.inc - Pure x86-64 NASM UDP + Real DHCPv4 Client (DISCOVER/OFFER/REQUEST/ACK)
;
; Acquire an IPv4 address, subnet mask and gateway. The direct X570-E desktop
; also uses option 6 for DNS and stays offline if no lease arrives. Other
; images retain their static fallback of 192.168.1.250/24 (gw 192.168.1.1).
; ============================================================================

%define DHCP_PORT_SERVER    67
%define DHCP_PORT_CLIENT    68
%define DHCP_MAGIC_LE       0x63538263  ; wire bytes 63 82 53 63
%define DHCP_STATE_IDLE     0
%define DHCP_STATE_DISCOVER 1
%define DHCP_STATE_REQUEST  2
%define DHCP_STATE_BOUND    3
%ifdef X570E_DIRECT
%define DHCP_STATE_NAK      4
%endif

; Fallback static config (network byte order as LE dwords):
%define NET_STATIC_IP       0xFA01A8C0  ; 192.168.1.250
%define NET_STATIC_MASK     0x00FFFFFF  ; 255.255.255.0
%define NET_STATIC_GW       0x0101A8C0  ; 192.168.1.1

; ----------------------------------------------------------------------------
; net_udp_send(edi=dst_ip_nbo, esi=src_port_hbo, edx=dst_port_hbo,
;              rcx=payload, r8d=len, r9=override_mac_or_0) -> eax = 1/0
; ----------------------------------------------------------------------------
net_udp_send:
    cmp r8d,1472
    ja .fail
    push rbx
    push r12
    push r13
    push r14
    mov r12d,edi                        ; dst_ip
    mov r13d,r8d                        ; payload_len
    mov r14,r9                          ; override_mac

    lea rbx,[net_udp_tx_buf]
    mov eax,esi
    rol ax,8
    mov [rbx+0],ax                      ; src_port (BE)
    mov eax,edx
    rol ax,8
    mov [rbx+2],ax                      ; dst_port (BE)
    lea eax,[r13d+8]
    rol ax,8
    mov [rbx+4],ax                      ; udp_len (BE)
    mov word [rbx+6],0                  ; checksum = 0 before compute

    lea rdi,[rbx+8]
    mov rsi,rcx
    mov ecx,r13d
    rep movsb

    ; Compute UDP checksum with IPv4 pseudo-header (RFC 768: 0 -> 0xFFFF)
    mov edi,[net_ip]
    mov esi,r12d
    mov dl,IP_PROTO_UDP
    mov rcx,rbx
    lea r8d,[r13d+8]
    call net_pseudo_cksum
    test ax,ax
    jnz .ck_ok
    mov ax,0xffff
.ck_ok:
    mov [rbx+6],ax

    mov edi,r12d
    mov esi,IP_PROTO_UDP
    mov rdx,rbx
    lea ecx,[r13d+8]
    mov r8,r14
    call net_ipv4_send

    pop r14
    pop r13
    pop r12
    pop rbx
    ret
.fail:
    xor eax,eax
    ret

; ----------------------------------------------------------------------------
; net_udp_rx(edi=src_ip_nbo, esi=dst_ip_nbo, rdx=udp_pkt, ecx=len)
; ----------------------------------------------------------------------------
net_udp_rx:
    cmp ecx,8
    jb .ret
    movzx eax,word [rdx+4]
    rol ax,8                            ; udp_len (HBO)
    cmp eax,8
    jb .ret
    cmp eax,ecx
    ja .ret
    movzx r8d,word [rdx+0]
    rol r8w,8                           ; src_port
    movzx r9d,word [rdx+2]
    rol r9w,8                           ; dst_port
%ifdef X570E_DIRECT
    cmp r8d,53
    je dns_rx                           ; verifies peer, local port and question
%endif
    cmp r9d,DHCP_PORT_CLIENT
    jne .ret
    cmp r8d,DHCP_PORT_SERVER
    jne .ret
    lea rsi,[rdx+8]                     ; dhcp_payload
    sub eax,8
    mov edx,eax                         ; dhcp_len
    jmp net_dhcp_rx
.ret:
    ret

; ----------------------------------------------------------------------------
; net_dhcp_send_msg(edi = msg_type: 1=DISCOVER, 3=REQUEST)
; ----------------------------------------------------------------------------
net_dhcp_send_msg:
    push rbx
    push r12
    mov r12d,edi                        ; msg_type
    lea rbx,[net_dhcp_buf]
    ; Zero 320 bytes
    mov rdi,rbx
    xor eax,eax
    mov ecx,320/8
    rep stosq

    mov byte [rbx+0],1                  ; op = BOOTREQUEST
    mov byte [rbx+1],1                  ; htype = Ethernet
    mov byte [rbx+2],6                  ; hlen = 6
    mov byte [rbx+3],0                  ; hops = 0
    mov eax,[dhcp_xid]
    mov [rbx+4],eax                     ; xid
%ifdef X570E_DIRECT
    ; The selecting REQUEST and its retries repeat the DISCOVER's secs.
    mov ax,[dhcp_secs_be]
    mov [rbx+8],ax
%endif
    xor eax,eax
    cmp byte [dhcp_bcast],0
    je .fl_ok
    mov ax,0x0080                       ; flags = 0x8000 BE (BROADCAST -> wire 80 00)
.fl_ok:
    mov [rbx+10],ax

    ; chaddr[0..5] = our MAC
    mov eax,[net_mac+0]
    mov [rbx+28],eax
    mov ax,[net_mac+4]
    mov [rbx+32],ax

    ; Magic cookie at +236
    mov dword [rbx+236],DHCP_MAGIC_LE

    ; Options cursor at +240
    lea rdi,[rbx+240]
    ; Option 53: DHCP Message Type
    mov byte [rdi+0],53
    mov byte [rdi+1],1
    mov [rdi+2],r12b
    add rdi,3

    cmp r12d,3                          ; DHCPREQUEST?
    jne .client_id
    ; Option 50: Requested IP Address
    mov byte [rdi+0],50
    mov byte [rdi+1],4
    mov eax,[dhcp_offered_ip]
    mov [rdi+2],eax
    add rdi,6
    ; Option 54: Server Identifier
    mov eax,[dhcp_server_ip]
    test eax,eax
    jz .client_id
    mov byte [rdi+0],54
    mov byte [rdi+1],4
    mov [rdi+2],eax
    add rdi,6

.client_id:
    ; Option 61: Client Identifier (type 1 + 6-byte MAC)
    mov byte [rdi+0],61
    mov byte [rdi+1],7
    mov byte [rdi+2],1
    mov eax,[net_mac+0]
    mov [rdi+3],eax
    mov ax,[net_mac+4]
    mov [rdi+7],ax
    add rdi,9

    ; Option 12: Hostname ("llm-asm")
    mov byte [rdi+0],12
    mov byte [rdi+1],7
    mov dword [rdi+2],'llm-'
    mov word [rdi+6],'as'
    mov byte [rdi+8],'m'
    add rdi,9

    ; Option 55: Parameter Request List (1=Subnet, 3=Router, 6=DNS)
    mov byte [rdi+0],55
    mov byte [rdi+1],3
    mov byte [rdi+2],1
    mov byte [rdi+3],3
    mov byte [rdi+4],6
    add rdi,5

    ; Option 255: End
    mov byte [rdi],255

    ; Send 300-byte DHCP UDP broadcast (src_ip=0.0.0.0 -> dst_ip=255.255.255.255)
    mov edi,0xffffffff
    mov esi,DHCP_PORT_CLIENT
    mov edx,DHCP_PORT_SERVER
    mov rcx,rbx
    mov r8d,300
    lea r9,[k_eth_bcast]
    call net_udp_send
%ifdef X570E_DIRECT
    cmp r12d,1
    jne .request
    inc dword [dhcp_discover_count]
    jmp .sent
.request:
    inc dword [dhcp_request_count]
.sent:
    test eax,eax
    jnz .done
    inc dword [dhcp_tx_failed]
.done:
%endif

    pop r12
    pop rbx
    ret

; ----------------------------------------------------------------------------
; net_dhcp_rx(edi=src_ip_nbo, rsi=pkt, edx=len)
; Parses OFFER and ACK. The direct desktop also handles a selected
; server's NAK while waiting for the ACK.
; ----------------------------------------------------------------------------
net_dhcp_rx:
    cmp byte [dhcp_state],DHCP_STATE_IDLE
    je .ret
    cmp byte [dhcp_state],DHCP_STATE_BOUND
%ifdef X570E_DIRECT
    jae .ret                            ; also ignore replies after a NAK
    inc dword [dhcp_reply_count]         ; UDP 67 -> 68, before matching xid
%else
    je .ret
%endif
    cmp edx,240
    jb .ret
    cmp byte [rsi+0],2                  ; op == BOOTREPLY?
    jne .ret
    mov eax,[dhcp_xid]
    cmp [rsi+4],eax                     ; xid match?
    jne .ret
    mov eax,[net_mac+0]
    cmp [rsi+28],eax                    ; chaddr[0..3] match?
    jne .ret
    mov ax,[net_mac+4]
    cmp [rsi+32],ax                     ; chaddr[4..5] match?
    jne .ret
    cmp dword [rsi+236],DHCP_MAGIC_LE   ; magic cookie match?
    jne .ret

    push rbx
    push r12
    push r13
    push r14
    push r15

    mov r12d,edi                        ; ip src_ip fallback for server_id
    mov r13,rsi                         ; pkt
    mov r14d,edx                        ; len

    xor ebx,ebx                         ; msg_type = 0
    mov r8d,NET_STATIC_MASK             ; default subnet mask 255.255.255.0
%ifdef X570E_DIRECT
    xor r9d,r9d                         ; siaddr names the next boot server
%else
    mov r9d,[r13+20]                    ; siaddr fallback
%endif
    mov r10d,0                          ; router gw = 0
%ifdef X570E_DIRECT
    ; An ACK may omit options from the OFFER. A preset /24 here used to
    ; override the offered prefix and route a local DNS query off-link.
    cmp byte [dhcp_state],DHCP_STATE_REQUEST
    jne .mask_ready
    xor r8d,r8d
.mask_ready:
    mov qword [dns_option],0
%endif

    ; Walk DHCP TLV options starting at offset 240
    mov ecx,240
.opt_lp:
    cmp ecx,r14d
    jae .opt_done
    movzx eax,byte [r13+rcx]
    cmp al,0                            ; PAD
    je .opt_pad
    cmp al,255                          ; END
    je .opt_done
    lea r11d,[ecx+2]
    cmp r11d,r14d
    ja .opt_done
    movzx r15d,byte [r13+rcx+1]         ; opt_len
    lea r11d,[r11d+r15d]
    cmp r11d,r14d
    ja .opt_done

    cmp al,53                           ; DHCP Message Type
    jne .chk_mask
    cmp r15d,1
    jb .opt_nxt
    movzx ebx,byte [r13+rcx+2]
    jmp .opt_nxt
.chk_mask:
    cmp al,1                            ; Subnet Mask
    jne .chk_gw
    cmp r15d,4
    jb .opt_nxt
    mov r8d,[r13+rcx+2]
    jmp .opt_nxt
.chk_gw:
    cmp al,3                            ; Router (Gateway)
    jne .chk_srv
    cmp r15d,4
    jb .opt_nxt
    mov r10d,[r13+rcx+2]
    jmp .opt_nxt
.chk_srv:
%ifdef X570E_DIRECT
    cmp al,6                            ; retain two distinct lease resolvers
    jne .server_id
    cmp r15d,4
    jb .opt_nxt
    test r15d,3
    jnz .opt_nxt
    lea rdx,[r13+rcx+2]
.resolver:
    mov eax,[rdx]
    test eax,eax
    jz .advance
    cmp eax,[dns_option]
    je .advance
    cmp dword [dns_option],0
    jne .secondary
    mov [dns_option],eax
.advance:
    add rdx,4
    sub r15d,4
    jnz .resolver
    jmp .opt_nxt
.secondary:
    cmp dword [dns_option+4],0
    jne .opt_nxt
    mov [dns_option+4],eax
    jmp .opt_nxt
.server_id:
%endif
    cmp al,54                           ; Server Identifier
    jne .opt_nxt
    cmp r15d,4
    jb .opt_nxt
    mov r9d,[r13+rcx+2]
    jmp .opt_nxt
.opt_pad:
    inc ecx
    jmp .opt_lp
.opt_nxt:
    mov ecx,r11d
    jmp .opt_lp

.opt_done:
%ifdef X570E_DIRECT
    cmp byte [dhcp_state],DHCP_STATE_REQUEST
    jne .server
    ; A DHCPNAK has zero yiaddr. Only an explicit matching option 54
    ; may reject this offer. Restart outside the receive callback.
    cmp ebx,6
    jne .check_ack
    test r9d,r9d
    jz .done
    cmp r9d,[dhcp_server_ip]
    jne .done
    inc dword [dhcp_nak_count]
    mov byte [dhcp_state],DHCP_STATE_NAK
    jmp .done
.check_ack:
    mov eax,[r13+16]
    cmp eax,[dhcp_offered_ip]
    jne .done
    test r9d,r9d
    jz .server
    cmp r9d,[dhcp_server_ip]
    jne .done
.server:
%endif
    test r9d,r9d
    jnz .srv_ok
    mov r9d,r12d                        ; fallback server_id = IPv4 src_ip
.srv_ok:
    mov eax,[r13+16]                    ; yiaddr
    test eax,eax
    jz .done

    ; Handle OFFER while in DISCOVER state
    cmp byte [dhcp_state],DHCP_STATE_DISCOVER
    jne .chk_ack
    cmp ebx,2                           ; DHCPOFFER
    jne .done
    mov [dhcp_offered_ip],eax
    mov [dhcp_server_ip],r9d
    mov [dhcp_offered_mask],r8d
    mov [dhcp_offered_gw],r10d
%ifdef X570E_DIRECT
    inc dword [dhcp_offer_count]
    mov rax,[dns_option]
    mov [dns_offer],rax
%endif
    mov byte [dhcp_state],DHCP_STATE_REQUEST
    mov edi,3                           ; immediately send DHCPREQUEST!
    call net_dhcp_send_msg
    jmp .done

.chk_ack:
    cmp byte [dhcp_state],DHCP_STATE_REQUEST
    jne .done
    cmp ebx,5                           ; DHCPACK
    jne .done
    mov [net_ip],eax
    test r8d,r8d
    jnz .mk_ok
    mov r8d,[dhcp_offered_mask]
.mk_ok:
    mov [net_mask],r8d
    test r10d,r10d
    jnz .gw_ok
    mov r10d,[dhcp_offered_gw]
.gw_ok:
    mov [net_gw],r10d
%ifdef X570E_DIRECT
    inc dword [dhcp_ack_count]
    mov rax,[dns_option]
    test rax,rax
    cmovz rax,[dns_offer]
    mov [dns_server],rax
%endif
    mov byte [dhcp_state],DHCP_STATE_BOUND
    mov byte [net_dhcp_ok],1

.done:
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbx
.ret:
    ret

; ----------------------------------------------------------------------------
; net_dhcp_acquire() -> eax = 1 if DHCP bound, 0 otherwise
; Runs a nine-second DISCOVER->OFFER->REQUEST->ACK loop using net_now_ms.
; ----------------------------------------------------------------------------
net_dhcp_acquire:
    push rbx
    push r12
    push r13

%ifdef X570E_DIRECT
    mov dword [dhcp_discover_count],0
    mov dword [dhcp_request_count],0
    mov dword [dhcp_offer_count],0
    mov dword [dhcp_nak_count],0
    mov dword [dhcp_ack_count],0
    mov dword [dhcp_tx_failed],0
    mov dword [dhcp_reply_count],0
    call net_now_ms
    mov r12,rax                         ; one deadline across NAK recovery
%endif
    ; Generate unique transaction ID from MAC + TSC
    rdtsc
    xor eax,[net_mac+2]
    xor eax,0x4c4c4d30                  ; '0MLL'
    mov [dhcp_xid],eax
%ifdef X570E_DIRECT
.begin:
    mov word [dhcp_secs_be],0
%endif
    mov dword [dhcp_offered_ip],0
    mov dword [dhcp_server_ip],0
    mov dword [dhcp_offered_mask],NET_STATIC_MASK
    mov dword [dhcp_offered_gw],0
%ifdef X570E_DIRECT
    mov qword [dns_offer],0
    mov qword [dns_server],0
    mov dword [dns_manual],0
    mov byte [dns_waiting],0
%endif
    mov byte [dhcp_state],DHCP_STATE_DISCOVER
%ifdef X570E_DIRECT
    mov byte [dhcp_bcast],1             ; prefer broadcast before assigning IP
%else
    mov byte [dhcp_bcast],0             ; start with standard unicast (0x0000), toggle on retry
%endif
    mov byte [net_dhcp_ok],0
    mov dword [net_ip],0

    ; Send initial DISCOVER
    mov edi,1
    call net_dhcp_send_msg

    call net_now_ms
%ifndef X570E_DIRECT
    mov r12,rax                         ; t_start
%endif
    mov r13,rax                         ; t_last_tx

.loop:
%ifdef X570E_DIRECT
    mov bl,[dhcp_state]
%endif
    call net_poll_rx_only
    cmp byte [dhcp_state],DHCP_STATE_BOUND
    je .bound

    call net_now_ms
%ifdef X570E_DIRECT
    ; A delayed OFFER triggers an immediate REQUEST in net_dhcp_rx.
    ; Time the next retry from that REQUEST instead of the last DISCOVER.
    cmp bl,[dhcp_state]
    cmovne r13,rax
%endif
    mov rbx,rax
    sub rbx,r12
    cmp rbx,9000                        ; 9.0s total timeout (allows dnsmasq 1-3s ping-check!)
    jae .timeout
%ifdef X570E_DIRECT
    cmp byte [dhcp_state],DHCP_STATE_NAK
    jne .retry
    cmp dword [dhcp_nak_count],1
    ja .timeout                         ; never loop on a rejecting server
    rdtsc
    or eax,1
    xor [dhcp_xid],eax                  ; cannot equal previous transaction ID
    jmp .begin
.retry:
%endif

    mov rbx,rax
    sub rbx,r13
    cmp byte [dhcp_state],DHCP_STATE_REQUEST
    je .chk_req_retry
    cmp rbx,1800                        ; retry DISCOVER every 1.8s (alternating unicast/bcast)
    jb .spin
    mov r13,rax
%ifdef X570E_DIRECT
    sub rax,r12                         ; elapsed ms bounded by nine seconds
    xor edx,edx
    mov ecx,1000
    div ecx
    rol ax,8
    mov [dhcp_secs_be],ax
%endif
    xor byte [dhcp_bcast],1
    mov edi,1
    call net_dhcp_send_msg
    jmp .spin

.chk_req_retry:
    cmp rbx,900                         ; retry REQUEST every 0.9s
    jb .spin
    mov r13,rax
    xor byte [dhcp_bcast],1
    mov edi,3
    call net_dhcp_send_msg

.spin:
    mov ecx,500
.sp_p:
    pause
    dec ecx
    jnz .sp_p
    jmp .loop

.bound:
    ; Announce new DHCP IP via Gratuitous ARP!
    call net_arp_announce
    mov eax,1
    pop r13
    pop r12
    pop rbx
    ret

.timeout:
%ifdef X570E_DIRECT
    ; Desktop networking requires an actual lease. Do not claim a static IP.
    mov byte [dhcp_state],DHCP_STATE_IDLE
    mov dword [net_ip],0
    mov dword [net_mask],0
    mov dword [net_gw],0
    mov qword [dns_server],0
    mov byte [net_dhcp_ok],0
%else
    ; Clean static fallback: 192.168.1.250/24, gateway 192.168.1.1
    mov byte [dhcp_state],DHCP_STATE_IDLE
    mov dword [net_ip],NET_STATIC_IP
    mov dword [net_mask],NET_STATIC_MASK
    mov dword [net_gw],NET_STATIC_GW
    mov byte [net_dhcp_ok],0
    call net_arp_announce
%endif
    xor eax,eax
    pop r13
    pop r12
    pop rbx
    ret
