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
    call eth_intel_diagnose
    pop rax
%endif
    test eax,eax
    jz .no_snp
    mov byte [m3b_net_up],1
.check:
    cmp byte [net_up],1
    jne .no_snp
    mov byte [eth_state],2              ; link unavailable
    call net_link_status
    test eax,eax
    jz .no_link
    mov byte [eth_state],3              ; DHCP unavailable
    cmp byte [net_dhcp_ok],1
    jne .no_lease
    cmp dword [net_ip],0
    je .no_lease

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
    chat_add eth_intel_ready
.up:
%endif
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
    jmp .fail
.no_snp:
    lea rdi,[chat_temp]
    chat_add eth_no_snp
%ifdef X570E_INTEL
    chat_add eth_intel_detail
%endif
    jmp .fail
.no_link:
    lea rdi,[chat_temp]
    chat_add eth_no_link
%ifdef X570E_INTEL
    chat_add eth_intel_port
%endif
    jmp .fail
.no_lease:
    lea rdi,[chat_temp]
    chat_add eth_no_lease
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
eth_no_link:     db 'No Ethernet link.',10,'Check the cable and try again.',10,0
eth_no_lease:    db 'No IPv4 lease from DHCP.',10,'Check the router and try again.',10,0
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
%ifdef X570E_INTEL
eth_intel_started: resb 1
eth_intel_stage: resb 1
eth_intel_status: resq 1
eth_intel_detail: resb 64
%endif
%endmacro
