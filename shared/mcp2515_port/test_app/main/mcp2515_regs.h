/* The MCP2515's instructions, registers and bits the conformance sequence
 * uses, from Microchip DS20001801J (p63 Table 11-2, p67 Table 12-1, p70
 * Figure 12-8). Kept apart from the host fake's header so the board image
 * does not build on test/. */
#ifndef MCP_CONF_REGS_H
#define MCP_CONF_REGS_H

#define MCPR_OP_RESET 0xC0
#define MCPR_OP_READ 0x03
#define MCPR_OP_WRITE 0x02
#define MCPR_OP_RTS 0x80
#define MCPR_OP_READ_STATUS 0xA0
#define MCPR_OP_BIT_MODIFY 0x05
#define MCPR_OP_READ_RX 0x90
#define MCPR_OP_LOAD_TX 0x40

#define MCPR_CANSTAT 0x0E
#define MCPR_CANCTRL 0x0F
#define MCPR_TEC 0x1C
#define MCPR_REC 0x1D
#define MCPR_CNF3 0x28
#define MCPR_CNF2 0x29
#define MCPR_CNF1 0x2A
#define MCPR_CANINTE 0x2B
#define MCPR_CANINTF 0x2C
#define MCPR_EFLG 0x2D
#define MCPR_TXB0CTRL 0x30
#define MCPR_RXB0CTRL 0x60
#define MCPR_RXB1CTRL 0x70

#define MCPR_TXB_ABTF 0x40
#define MCPR_TXB_MLOA 0x20
#define MCPR_TXB_TXERR 0x10
#define MCPR_TXB_TXREQ 0x08
#define MCPR_TXB_TXP 0x03

#define MCPR_INTF_RX0IF 0x01
#define MCPR_INTF_RX1IF 0x02
#define MCPR_INTF_TX0IF 0x04

#define MCPR_EFLG_TXBO 0x20
#define MCPR_EFLG_RX0OVR 0x40
#define MCPR_EFLG_RX1OVR 0x80

#define MCPR_MODE_MASK 0xE0
#define MCPR_MODE_NORMAL 0x00
#define MCPR_MODE_LOOPBACK 0x40
#define MCPR_MODE_CONFIG 0x80
#define MCPR_CANCTRL_ABAT 0x10

#endif
