/*
 * This file is part of the WiCAN project.
 *
 * Copyright (C) 2022  Meatpi Electronics.
 * Written by Ali Slim <ali@meatpi.com>
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
 * GNU General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <http://www.gnu.org/licenses/>.
 */

#ifndef __WIFI_NETWORK_H__
#define __WIFI_NETWORK_H__

#include <stdbool.h>
#include <stdint.h>
#include "esp_wifi_types.h"

/*
 * THE PROJECT SUPPLIES THE WI-FI SETTINGS (shared/web_ota SPEC N4). This
 * component reads no storage. wifi_network_init() copies every value it
 * keeps, so the settings may live on the caller's stack. The driver keeps
 * its configuration in RAM (WIFI_STORAGE_RAM) and writes none of it to NVS.
 * Moved from vtrux/wican, where it read config.json through the config
 * server's getters; vtrux/wican now hands it those values.
 */
typedef struct
{
    const char *ap_ssid;            /* the AP's SSID */
    const char *ap_password;        /* the AP's password */
    uint8_t ap_channel;             /* the AP's channel */
    const char *ap_ip;              /* the AP's address, also its gateway, dotted */
    const char *ap_netmask;         /* the AP's netmask, dotted */
    bool sta_enabled;               /* AP and STA; false: AP only */
    const char *sta_ssid;           /* with sta_enabled: the STA's SSID */
    const char *sta_password;       /* with sta_enabled: the STA's password */
    wifi_auth_mode_t sta_auth_threshold;    /* the STA's security: the weakest accepted */
    bool ap_auto_disable;           /* the AP turns off while the STA is connected */
    bool power_save;                /* WIFI_PS_MIN_MODEM; false: WIFI_PS_NONE */
    const char *hostname;           /* the STA interface's host name */
    /* Called on the event task with the STA's address, dotted, when it gets
     * one, except when ap_auto_disable is turning the AP off. May be NULL. */
    void (*sta_got_ip)(const char *ip);
    /* Called by the connect task before each STA connect attempt; it returns
     * when the project lets the STA connect. May be NULL: no wait. */
    void (*wait_awake)(void);
} wifi_network_settings_t;

bool wifi_network_is_connected(void);
void wifi_network_init(const wifi_network_settings_t *settings);
void wifi_network_deinit(void);
void wifi_network_restart(void);
#endif
