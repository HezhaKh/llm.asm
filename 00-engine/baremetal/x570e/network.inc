; Start the network once. A missing NIC, cable or lease never blocks the
; OS indefinitely. /net and local device requests can retry after a failure.
wm_ethernet_init:
    mov edi,M3_WD_SERVE
    call m3_wd
    call ethernet_status
    push rdi
    push rax
    test eax,eax
    jnz .ready
    mov byte [wm_lan],0
    lea rdi,[wm_no_snp]
    cmp byte [eth_state],1
    je .log
    lea rdi,[wm_no_link]
    cmp byte [eth_state],2
    je .log
    lea rdi,[wm_no_dhcp]
    cmp byte [eth_state],3
    je .log
    lea rdi,[wm_no_gateway]
    jmp .log
.ready:
    lea rdi,[wm_lease]
    cmp dword [dns_manual],0
    jne .log
    cmp dword [dns_server],0
    jne .log
    lea rdi,[wm_no_dns]
.log:
    call trace_puts
    pop rax
    pop rdi
    ret

wm_net_status:
    call wm_ethernet_init
.show:
    call wm_chat_puts
    cmp byte [wm_lan],1
    je .active
    lea rdi,[wm_wired]
    jmp wm_chat_puts
.active:
    lea rdi,[wm_server]
    call wm_chat_puts
    lea rdi,[http_token]
    call wm_chat_puts
    jmp wm_chat_nl

; Only a local command enables the upstream server. Leave hardware tools
; local, even if the user enables the upstream remote OS tools separately.
wm_lan_command:
    lea rdi,[agent_input_buf]
    lea rsi,[wm_lan_off]
    call tc_streq
    test eax,eax
    jnz .disable
    lea rdi,[agent_input_buf]
    lea rsi,[wm_lan_on]
    call tc_streq
    test eax,eax
    jz .out
    call wm_ethernet_init
    test eax,eax
    jz .report
    cmp byte [wm_lan],0
    jne .report
    call http_init_token
    cmp byte [http_token],0
    je .no_token
    call net_tcp_init
    mov byte [wm_lan],1
    lea rdi,[chat_temp]
.report:
    call wm_net_status.show
    jmp .done
.disable:
    mov byte [wm_lan],0
    mov byte [http_token],0
    lea rdi,[wm_wired]
    jmp .say
.no_token:
    lea rdi,[wm_no_token]
.say:
    call wm_chat_puts
.done:
    mov eax,1
.out:
    ret

; A local diagnostic, independent of the model and its tool selection.
; Do not contact a public host as a side effect of booting the desktop.
wm_net_probe:
    lea rdi,[agent_input_buf]
    lea rsi,[wm_test_cmd]
    call tc_streq
    test eax,eax
    jz wm_dns_command
    call wm_ethernet_init
    test eax,eax
    jz .show
    lea rdi,[tool_http_q]
    lea rsi,[wm_test_url]
    call tool_confirm
    test eax,eax
    jz .cancel
    lea rdi,[wm_test_url]
    call web_fetch
    lea rdi,[wm_test_ok]
    test eax,eax
    jnz .show
    lea rdi,[web_result]                ; fixed error, never web content
    jmp .show
.cancel:
    lea rdi,[tool_cancel]
.show:
    call wm_chat_puts
    call wm_chat_nl
    mov eax,1
.out:
    ret

; A local setting for networks whose advertised DNS is unavailable.
; No queries are sent by this command. A disconnect clears the override.
wm_dns_command:
    lea rdi,[agent_input_buf]
    lea rsi,[wm_dns_prefix]
    call web_prefix
    jne .other
    cmp byte [rdi],' '
    jne .usage
    inc rdi
    push rdi
    call wm_ethernet_init
    pop rdx
    test eax,eax
    jz .say
    mov rdi,rdx
    cmp dword [rdi],'auto'
    jne .parse
    cmp byte [rdi+4],0
    jne .usage
    xor eax,eax
    jmp .apply
.parse:
    call web_parse_ipv4
    call dns_check_peer
    test eax,eax
    jz .usage
.apply:
    mov [dns_manual],eax
    call wm_net_status
    jmp .handled
.usage:
    lea rdi,[wm_dns_help]
.say:
    call wm_chat_puts
.handled:
    mov eax,1
    ret
.other:
    jmp wm_port_command

; A local port request changes only the network selection for this boot.
; Retry DHCP in place on the same adapter. A real port change releases it.
wm_port_command:
    lea rdi,[agent_input_buf]
    lea rsi,[wm_port_intel]
    call tc_streq
    test eax,eax
    mov eax,0x15398086
    jnz .choose
    lea rdi,[agent_input_buf]
    lea rsi,[wm_port_rtl]
    call tc_streq
    test eax,eax
    mov eax,0x812510ec
    jnz .choose
    lea rdi,[agent_input_buf]
    lea rsi,[wm_port_auto]
    call tc_streq
    test eax,eax
    jz .other
    xor eax,eax
.choose:
    cmp byte [wm_lan],0
    jne .busy
    mov [net_snp_preferred],eax
    cmp byte [m3b_net_up],1
    jne .start
    cmp eax,[net_pci_id]
    jne .switch
    call ethernet_forget_lease
    jmp .start
.switch:
    call ethernet_stop
.start:
    call wm_net_status
    mov eax,1
    ret
.busy:
    lea rdi,[wm_port_busy]
    call wm_chat_puts
    mov eax,1
    ret
.other:
    xor eax,eax
    ret

%macro WM_NETWORK_DATA 0
wm_port_intel: db '/net intel',0
wm_port_rtl: db '/net realtek',0
wm_port_auto: db '/net auto',0
wm_port_busy: db 'Use /lan off before switching Ethernet ports.',10,0
wm_dns_prefix: db '/net dns',0
wm_dns_help: db 'Use /net dns <IPv4> for this lease or /net dns auto to restore DHCP DNS.',10,0
wm_test_cmd: db '/net test',0
wm_test_url: db 'http://example.com/',0
wm_test_ok: db 'Public HTTP check returned 200 from example.com.',0
wm_lan_on: db '/lan on',0
wm_lan_off: db '/lan off',0
wm_wired: db '/net test checks public HTTP. /net dns <IPv4> or /net dns auto.',10,'Choose /net intel, /net realtek or /net auto.',10,'LAN server off. /lan on to share on a trusted network.',10,0
wm_server: db 'LAN server on port 8080. /lan off to stop. Token: ',0
wm_no_token: db 'No secure token. Server remains off.',10,0
wm_no_snp: db 'Ethernet: no usable UEFI SNP adapter.',10,0
wm_no_link: db 'Ethernet: adapter reports no link and no DHCP lease.',10,0
wm_no_dhcp: db 'Ethernet: no DHCP lease.',10,0
wm_no_gateway: db 'Ethernet: no default gateway.',10,0
wm_no_dns: db 'Ethernet: DHCP and route, no DNS.',10,0
wm_lease: db 'Ethernet: DHCP lease, gateway and DNS configured.',10,0
%endmacro
