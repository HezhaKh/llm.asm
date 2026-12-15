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
    jz .out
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

%macro WM_NETWORK_DATA 0
wm_test_cmd: db '/net test',0
wm_test_url: db 'http://example.com/',0
wm_test_ok: db 'Public HTTP check returned 200 from example.com.',0
wm_lan_on: db '/lan on',0
wm_lan_off: db '/lan off',0
wm_wired: db '/net test checks public HTTP. LAN server off. /lan on to share on a trusted network.',10,0
wm_server: db 'LAN server on port 8080. /lan off to stop. Token: ',0
wm_no_token: db 'No secure token. Server remains off.',10,0
wm_no_snp: db 'Ethernet: no usable UEFI SNP adapter.',10,0
wm_no_link: db 'Ethernet: cable link down.',10,0
wm_no_dhcp: db 'Ethernet: no DHCP lease.',10,0
wm_no_gateway: db 'Ethernet: no default gateway.',10,0
wm_no_dns: db 'Ethernet: DHCP and route, no DNS.',10,0
wm_lease: db 'Ethernet: DHCP, gateway and DNS ready.',10,0
%endmacro
