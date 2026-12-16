; X570-E desktop Ethernet is a synchronous client. Boot has already
; installed net_snp_bs and calibrated the clock, but has not started SNP.
; ethernet_status() -> RDI = chat_temp, EAX = 1 for a usable DHCP route.
; Render only local adapter names and addresses, never request contents.
ethernet_status:
    mov byte [eth_state],1              ; firmware interface unavailable
    cmp byte [m3b_net_up],1
    je .check
    call net_stack_init
%ifdef X570E_INTEL
    push rax
    cmp dword [net_snp_preferred],0x812510ec
    jne .diagnose
    cmp byte [eth_intel_stage],0
    jne .diagnose
%ifdef X570E_TRACE
    lea rdi,[eth_no_realtek]
    call trace_puts
%endif
    jmp .diagnosed
.diagnose:
    call eth_intel_diagnose
.diagnosed:
    pop rax
%endif
    test eax,eax
    jz .no_snp
    mov byte [m3b_net_up],1
.check:
    cmp byte [net_up],1
    jne .no_snp
    cmp byte [net_snp_ready],1
    jne .no_snp
    cmp byte [net_dhcp_ok],1
    jne .acquire
    cmp dword [net_ip],0
    je .acquire
    call net_link_status
    test eax,eax
    jnz .online
    ; Some SNPs keep a stale media flag even after a completed exchange.
    cmp byte [eth_ack_without_link],1
    je .format
.acquire:
    ; Retain the selected SNP on transient failures. Closing the I211 here
    ; can reset its PHY and restart negotiation on every /net request.
    call ethernet_forget_lease
    call net_wait_link_ready
    mov [eth_before],al
%ifdef X570E_TRACE
    call eth_trace_start
%endif
    ; A link can come up between polls. Always attempt bounded DHCP, even
    ; when GetStatus still says down. A valid ACK proves packet exchange.
    call net_dhcp_acquire
    call net_link_status
    mov [eth_after],al
%ifdef X570E_TRACE
    call eth_trace_dhcp
%endif
    cmp byte [net_dhcp_ok],1
    jne .unbound
    cmp dword [net_ip],0
    je .unbound
    cmp byte [eth_after],0
    sete byte [eth_ack_without_link]
    jmp .format
.online:
    mov byte [eth_ack_without_link],0
.format:

    lea rdi,[chat_temp]
    chat_add eth_dhcp
    mov rsi,[net_name_ptr]              ; static ASCII from net_pci_id_table
    call chat_append
    chat_add eth_ip
    mov esi,[net_ip]
    call net_fmt_ip
    mov rdi,rax
    chat_add eth_gateway
    mov esi,[net_gw]
    call .address
    chat_add eth_dns
    mov esi,[dns_server]
    cmp dword [dns_manual],0
    je .lease_dns
    mov esi,[dns_manual]
    call .address
    chat_add eth_manual
    jmp .addresses_done
.lease_dns:
    call .address
    mov esi,[dns_secondary]
    test esi,esi
    jz .addresses_done
    chat_add eth_dns2
    mov esi,[dns_secondary]
    call .address
.addresses_done:
    mov byte [eth_state],4              ; no default gateway
    cmp dword [net_gw],0
    je .no_route
    chat_add eth_lf
%ifdef X570E_INTEL
    cmp byte [eth_intel_started],1
    jne .up
    cmp dword [net_pci_id],0x812510ec
    je .up
    chat_add eth_intel_ready
.up:
%endif
    cmp byte [eth_ack_without_link],1
    jne .success
    chat_add eth_late_link
.success:
    mov byte [eth_state],0
    mov eax,1
    jmp .return
.address:
    test esi,esi
    jz .absent
    call net_fmt_ip
    mov rdi,rax
    ret
.absent:
    chat_add eth_none
    ret
.no_route:
    chat_add eth_route_error
    jmp .retry
.no_snp:
    lea rdi,[chat_temp]
    cmp dword [net_snp_preferred],0x812510ec
    jne .generic
    chat_add eth_no_realtek
    jmp .fail
.generic:
    chat_add eth_no_snp
%ifdef X570E_INTEL
    chat_add eth_intel_detail
%endif
    jmp .fail
.unbound:
    lea rdi,[chat_temp]
    mov rsi,[net_name_ptr]
    call chat_append
    chat_add eth_lf
    cmp byte [eth_after],0
    jne .no_lease
.no_link:
    mov byte [eth_state],2
    chat_add eth_no_link
%ifdef X570E_INTEL
    chat_add eth_intel_port
%endif
    jmp .retry
.no_lease:
    mov byte [eth_state],3
    chat_add eth_no_lease
    lea rsi,[eth_no_offer]
    cmp dword [dhcp_offer_count],0
    je .tx
    lea rsi,[eth_no_ack]
    cmp dword [dhcp_nak_count],0
    je .detail
    lea rsi,[eth_rejected]
    jmp .detail
.tx:
    mov eax,[dhcp_discover_count]
    test eax,eax
    jz .detail
    cmp eax,[dhcp_tx_failed]
    jne .detail
    lea rsi,[eth_tx_error]
.detail:
    call chat_append
.retry:
    call ethernet_forget_lease
    xor eax,eax
    jmp .return
.fail:
    call ethernet_stop
    xor eax,eax
.return:
    lea rdi,[chat_temp]
    ret

; Idempotent. Do not leave a stale lease or client receive hook active.
ethernet_stop:
    call m3b_net_stop
    mov byte [net_up],0
ethernet_forget_lease:
    lea rdi,[net_arp_table]
    xor eax,eax
    mov ecx,(ARP_TABLE_SIZE * ARP_ENTRY_SIZE) / 8
    rep stosq
    mov byte [eth_ack_without_link],0
    mov byte [net_dhcp_ok],0
    mov byte [dhcp_state],0             ; DHCP_STATE_IDLE
    mov byte [tcpc_state],0             ; TCPC_CLOSED
    mov byte [dns_waiting],0
    mov dword [net_ip],0
    mov dword [net_mask],0
    mov dword [net_gw],0
    mov dword [dns_server],0
    mov dword [dns_secondary],0
    mov dword [dns_manual],0
    mov dword [dns_peer],0
    ret

%ifdef X570E_TRACE
; The UI formats its result after this trace. Use only fixed labels, the
; selected PCI table name and aggregate counters. Exclude MAC/IP data.
eth_trace_start:
    mov rax,[net_rx_pkts]
    mov [eth_rx_base],rax
    mov rax,[net_tx_pkts]
    mov [eth_tx_base],rax
    lea rdi,[chat_temp]
    chat_add eth_port_tag
    mov rsi,[net_name_ptr]
    call chat_append
    chat_add eth_i211_tag
    movzx eax,byte [net_snp_ports]
    and eax,1
    call chat_uint
    chat_add eth_rtl_tag
    movzx eax,byte [net_snp_ports]
    shr eax,1
    call chat_uint
    chat_add eth_filter_tag
    mov eax,[net_snp_filter_rc]
    call chat_uint
    chat_add eth_lf
    lea rdi,[chat_temp]
    jmp trace_puts

%macro eth_field 2
    chat_add %1
    mov eax,[%2]
    call chat_uint
%endmacro
eth_trace_dhcp:
    lea rdi,[chat_temp]
    chat_add eth_link_tag
    movzx eax,byte [eth_before]
    call chat_uint
    chat_add eth_to_tag
    movzx eax,byte [eth_after]
    call chat_uint
    eth_field eth_status_tag,net_snp_status_rc
    chat_add eth_tx_tag
    mov rax,[net_tx_pkts]
    sub rax,[eth_tx_base]
    call chat_uint
    chat_add eth_rx_tag
    mov rax,[net_rx_pkts]
    sub rax,[eth_rx_base]
    call chat_uint
    eth_field eth_discover_tag,dhcp_discover_count
    eth_field eth_offer_tag,dhcp_offer_count
    eth_field eth_request_tag,dhcp_request_count
    eth_field eth_ack_tag,dhcp_ack_count
    eth_field eth_nak_tag,dhcp_nak_count
    eth_field eth_reply_tag,dhcp_reply_count
    eth_field eth_tx_fail_tag,dhcp_tx_failed
    chat_add eth_lf
    lea rdi,[chat_temp]
    jmp trace_puts
%endif

%ifdef X570E_INTEL
; Only fixed startup stages and a firmware return code go into the trace.
; The 64-byte buffer fits a single 32-character label and a 64-bit status.
eth_intel_diagnose:
    movzx eax,byte [eth_intel_stage]
    cmp eax,8
    ja .done
    lea rsi,[eth_intel_labels]
    movzx eax,byte [rsi+rax]
    add rsi,rax
    cmp byte [eth_intel_stage],8
    jne .copy
    cmp dword [net_pci_id],0x812510ec
    je .copy
    cmp byte [eth_intel_started],1
    jne .copy
    lea rsi,[eth_intel_ready]
.copy:
    lea rdi,[eth_intel_detail]
.next:
    lodsb
    test al,al
    jz .status
    stosb
    jmp .next
.status:
    mov rdx,[eth_intel_status]
    test rdx,rdx
    jz .end
    mov eax,'EFI '
    stosd
    mov ecx,16
    lea rsi,[k_ns_hex]
.hex:
    rol rdx,4
    mov eax,edx
    and eax,15
    mov al,[rsi+rax]
    stosb
    loop .hex
    mov al,10
    stosb
.end:
    mov byte [rdi],0
%ifdef X570E_TRACE
    lea rdi,[eth_intel_detail]
    call trace_puts
%endif
.done:
    ret
%endif

%macro ETHERNET_DATA 0
eth_dhcp:        db 'DHCP on ',0
eth_ip:          db 10,'IPv4     ',0
eth_gateway:     db 10,'Gateway  ',0
eth_dns:         db 10,'DNS      ',0
eth_dns2:        db 10,'DNS 2    ',0
eth_manual:      db ' (manual)',0
eth_lf:          db 10,0
eth_none:        db 'none',0
eth_route_error: db 10,'Offline. No default gateway.',10,0
eth_no_snp:      db 'No usable UEFI Ethernet (SNP).',10,'Check UEFI Network Stack and',10,'the onboard LAN settings.',10,0
eth_no_realtek:  db 'RTL8125 has no usable firmware SNP. Use /net intel or enable the UEFI network stack.',10,0
eth_late_link:   db 'DHCP succeeded despite the adapter reporting no link.',10,0
eth_no_link:     db 'No Ethernet link. Adapter kept open. Check cable and retry /net.',10,0
eth_no_lease:    db 'No IPv4 lease from DHCP. Adapter kept open. Retry /net.',10,0
eth_no_offer:    db 'No matching offer from a DHCP server.',10,0
eth_no_ack:      db 'Received a DHCP offer but no matching acknowledgment.',10,0
eth_rejected:    db 'The server rejected a DHCP request.',10,0
eth_tx_error:    db 'The Ethernet adapter could not send the DHCP requests.',10,0
%ifdef X570E_TRACE
eth_port_tag:     db 'Ethernet selected ',0
eth_i211_tag:     db ' | SNP I211=',0
eth_rtl_tag:      db ' RTL8125=',0
eth_filter_tag:   db ' filter_rc=',0
eth_link_tag:     db 'DHCP carrier=',0
eth_to_tag:       db '->',0
eth_status_tag:   db ' status_rc=',0
eth_tx_tag:       db ' TX=',0
eth_rx_tag:       db ' RX=',0
eth_discover_tag: db ' discover=',0
eth_offer_tag:    db ' offer=',0
eth_request_tag:  db ' request=',0
eth_ack_tag:      db ' ack=',0
eth_nak_tag:      db ' nak=',0
eth_reply_tag:    db ' replies=',0
eth_tx_fail_tag:  db ' tx_failed=',0
%endif
%ifdef X570E_INTEL
eth_intel_labels:
    db .firmware-eth_intel_labels,.none-eth_intel_labels,.path-eth_intel_labels
    db .load-eth_intel_labels,.start-eth_intel_labels,.bind-eth_intel_labels
    db .snp-eth_intel_labels,.init-eth_intel_labels,.firmware-eth_intel_labels
.none:     db 'No supported Intel NIC on PCI.',10,0
.path:     db 'Intel driver path unavailable.',10,0
.load:     db 'Intel driver load failed.',10,0
.start:    db 'Intel driver start failed.',10,0
.bind:     db 'Intel driver bind failed.',10,0
.snp:      db 'No SNP after Intel driver bind.',10,0
.init:     db 'SNP initialization failed.',10,0
.firmware: db 'Firmware SNP initialized.',10,0
eth_intel_ready: db 'Embedded Intel driver started.',10,0
eth_intel_port: db 'Try the Intel 1G LAN port.',10,0
align 16, db 0
eth_intel_driver:
    incbin "intel.efidrv"
eth_intel_driver_end:
%endif
%endmacro

%macro ETHERNET_BSS 0
eth_state: resb 1
eth_before: resb 1
eth_after: resb 1
eth_ack_without_link: resb 1
%ifdef X570E_TRACE
eth_rx_base: resq 1
eth_tx_base: resq 1
%endif
%ifdef X570E_INTEL
eth_intel_started: resb 1
eth_intel_stage: resb 1
eth_intel_status: resq 1
eth_intel_detail: resb 64
%endif
%endmacro
