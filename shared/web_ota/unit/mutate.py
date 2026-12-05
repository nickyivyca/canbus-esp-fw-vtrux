#!/usr/bin/env python3
"""Break vtrux/web_ota one behaviour at a time; its unit tests must fail on each.

The implementor's (README.md), beside the unit tests it scores. Each mutant
below undoes one behaviour in a copy of web_ota.c, ota_health.c or
wifi_network.c, and builds and runs the four unit binaries against the copy;
a mutant is caught when any of them fails. The run passes only if the
unmutated build passes and every mutant builds and fails. A mutant that does
not build is not a catch, and one whose text does not occur exactly once ran
nothing; either fails the run. Self-checks, not verification.

    python3.13 -B shared/web_ota/unit/mutate.py [--only N,N...] [--cc gcc]

From the repo root, where make and the C compiler are (Linux, or WSL). The
copies and binaries go in this run's own folder in the worktree's scratch/,
scratch/web_ota-unit-mutants/<time>_<pid>/, removed when the run ends, pass
or fail (AGENTS.md "Removing scratch").
"""
import argparse
import os
import shutil
import stat
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
COMPONENTS = ("shared/web_ota",)
UNIT = "shared/web_ota/unit"
WO = "shared/web_ota/web_ota.c"
OH = "shared/web_ota/ota_health.c"
WN = "shared/web_ota/wifi_network.c"
BINS = ("test_web_ota", "test_ota_health", "test_ota_health_fault", "test_wifi_network")

# (name, file, text, its replacement). Each text occurs once in its file.
MUTANTS = [
    # N5: the table and the hooks
    ("own handlers left out of the table", WO,
     "    size_t n = WEB_OTA_OWN_HANDLERS;\n", "    size_t n = 0;\n"),
    ("hook counts left out of the table", WO,
     "        n += s_hooks[i].count;\n", "        n += 0;\n"),
    ("health bit before the hooks", WO,
     "    for (size_t i = 0; i < s_hook_n; i++)\n    {\n        s_hooks[i].hook(server, restart);\n    }\n"
     "    ota_health_report(OTA_HEALTH_HTTPD);\n",
     "    ota_health_report(OTA_HEALTH_HTTPD);\n"
     "    for (size_t i = 0; i < s_hook_n; i++)\n    {\n        s_hooks[i].hook(server, restart);\n    }\n"),
    ("hooks told it is the first start", WO,
     "        s_hooks[i].hook(server, restart);\n", "        s_hooks[i].hook(server, false);\n"),
    ("hooks called in reverse order", WO,
     "    for (size_t i = 0; i < s_hook_n; i++)\n    {\n        s_hooks[i].hook(server, restart);\n    }\n",
     "    for (size_t i = s_hook_n; i-- > 0; )\n    {\n        s_hooks[i].hook(server, restart);\n    }\n"),
    ("reboot endpoint not registered", WO,
     "    httpd_register_uri_handler(server, &system_reboot);\n", ""),
    ("registration after the start allowed", WO,
     "    if (s_started)\n    {\n        return ESP_ERR_INVALID_STATE;\n    }\n    if (s_hook_n >= WEB_OTA_MAX_HOOKS)",
     "    if (s_hook_n >= WEB_OTA_MAX_HOOKS)"),
    ("NULL hook taken", WO,
     "    if (hook == NULL)\n    {\n        return ESP_ERR_INVALID_ARG;\n    }\n", ""),
    ("one hook too many taken", WO,
     "    if (s_hook_n >= WEB_OTA_MAX_HOOKS)", "    if (s_hook_n > WEB_OTA_MAX_HOOKS)"),
    ("a second start starts again", WO,
     "    if (server != NULL)\n    {\n        return server;\n    }\n    s_started = true;",
     "    s_started = true;"),
    # N9
    ("server core not passed", WO, "\tconfig.core_id = s_core;\n", ""),
    # N6: the gate
    ("refusal taken as go ahead", WO, "    if(ob == WEB_OTA_REFUSED)\n", "    if(0)\n"),
    ("no answer taken as go ahead", WO, "    if(ob != WEB_OTA_GO)\n", "    if(0)\n"),
    ("failed exit not told", WO,
     "    if(!succeeded)\n    {\n        gate_failed();\n    }\n",
     "    if(!succeeded)\n    {\n        (void)gate_failed;\n    }\n"),
    ("project bodies ignored", WO,
     "    return (s_gate.refused_body != NULL) ? s_gate.refused_body : \"OTA refused\";",
     "    return \"OTA refused\";"),
    # N7, N8: the restart
    ("no restart after a complete upload", WO,
     "    restart_schedule(PENDING_IMAGE);\n    *succeeded = true;", "    *succeeded = true;"),
    ("no restart from the reboot endpoint", WO,
     "\trestart_schedule(PENDING_REBOOT);\n    // esp_restart();", "    // esp_restart();"),
    ("restart timer one-shot", WO,
     "                         pdTRUE,\n", "                         pdFALSE,\n"),
    ("timer callback does not restart", WO,
     "//\t    vTaskDelay(1000 / portTICK_PERIOD_MS);\n        esp_restart();\n",
     "//\t    vTaskDelay(1000 / portTICK_PERIOD_MS);\n"),
    # N15: the restart gate
    ("N15 reboot not asked when requested", WO,
     "\tif (s_rgate.restart != NULL\n\t    && s_rgate.restart(WEB_OTA_RESTART_REBOOT, WEB_OTA_RESTART_REQUESTED) != WEB_OTA_GO)\n",
     "\tif (0)\n"),
    ("N15 image not asked when requested", WO,
     "        if (s_rgate.restart(WEB_OTA_RESTART_IMAGE, WEB_OTA_RESTART_REQUESTED) != WEB_OTA_GO)\n",
     "        if (0)\n"),
    ("N15 boot partition set when requested, with the gate", WO,
     "    if (s_rgate.restart == NULL)\n    {\n        err = esp_ota_set_boot_partition(update_partition);\n",
     "    if (1)\n    {\n        err = esp_ota_set_boot_partition(update_partition);\n"),
    ("N15 refused image's 403 skipped, upload carries on", WO,
     "            return ESP_OK;  /* the body is all read */\n", ""),
    ("N15 not asked at the moment", WO,
     "    if (s_rgate.restart(cause, WEB_OTA_RESTART_NOW) != WEB_OTA_GO)\n", "    if (0)\n"),
    ("N15 the moment asks the wrong cause", WO,
     "(asked == PENDING_IMAGE) ? WEB_OTA_RESTART_IMAGE : WEB_OTA_RESTART_REBOOT;",
     "WEB_OTA_RESTART_REBOOT;"),
    ("N15 boot partition not set at the moment", WO,
     "            err = esp_ota_set_boot_partition(s_pending_image);\n", ""),
    ("N15 restarts though the boot partition was not set", WO,
     "        if (err != ESP_OK)\n        {\n            ESP_LOGE(TAG, \"esp_ota_set_boot_partition failed (%s); nothing restarts\",",
     "        if (0)\n        {\n            ESP_LOGE(TAG, \"esp_ota_set_boot_partition failed (%s); nothing restarts\","),
    ("N15 refused at the moment: ota_failed() not called", WO,
     "    if (asked == PENDING_IMAGE)\n    {\n        gate_failed();\n    }\n", ""),
    ("N15 refused at the moment: the cause stays", WO,
     "    s_pending = PENDING_NONE;\n    s_pending_image = NULL;\n}\n", "}\n"),
    ("N15 timer not stopped with the gate", WO,
     "    xTimerStop(xrestartTimer, 0);\n", ""),
    ("N15 the moment asked on the timer task", WO,
     "    if (xTaskCreatePinnedToCore(restart_now_task, \"web_ota_rst\", RESTART_TASK_STACK, NULL,\n"
     "                                RESTART_TASK_PRIO, NULL, s_core) != pdPASS)\n",
     "    restart_now_task(NULL);\n    if (0)\n"),
    ("N15 a failed task start: ota_failed() not called", WO,
     "        restart_refused(s_pending);\n", ""),
    ("N15 a project's own restart gated", WO,
     "    if (s_rgate.restart == NULL || s_pending == PENDING_PROJECT)\n",
     "    if (s_rgate.restart == NULL)\n"),
    ("N15 a later cause replaces a higher one", WO,
     "    if (cause > s_pending)\n", "    if (1)\n"),
    ("N15 the gate registered after the start", WO,
     "    if (s_started)\n    {\n        return ESP_ERR_INVALID_STATE;\n    }\n    if (gate != NULL)\n    {\n        s_rgate = *gate;",
     "    if (gate != NULL)\n    {\n        s_rgate = *gate;"),
    ("N15 no generic body", WO,
     "        : \"restart refused; nothing restarts\";", "        : \"\";"),
    # W12-W16 on the moved upload
    ("W14 whole-slot erase", WO,
     "OTA_WITH_SEQUENTIAL_WRITES, &update_handle", "OTA_SIZE_UNKNOWN, &update_handle"),
    ("W12 no abort on a reset mid-body", WO,
     "             * returned without this, so each such upload leaked it.\n             */\n"
     "            esp_ota_abort(update_handle);\n",
     "             * returned without this, so each such upload leaked it.\n             */\n"),
    ("W13 the start's stall one timeout late", WO,
     "if (max_timeouts > 0 && ++*timeouts >= max_timeouts)",
     "if (max_timeouts > 0 && ++*timeouts > max_timeouts)"),
    ("W16 no blank line accepted", WO,
     "            if (nl2[1] != '\\r' || nl2[2] != '\\n')\n", "            if (0)\n"),
    ("size limit gone", WO,
     "    if (req->content_len > MAX_FILE_SIZE)\n", "    if (0)\n"),
    # N11's fixes
    ("N11.1 a failed begin's record not ended", WO,
     "        if (update_handle != 0)\n        {\n            esp_ota_abort(update_handle);\n        }\n", ""),
    ("N11.2 no update partition goes on", WO,
     "    if (update_partition == NULL)\n    {\n", "    if (0)\n    {\n"),
    ("N11.3 the old limit text", WO,
     "#define MAX_FILE_SIZE_STR \"2000 KiB\"", "#define MAX_FILE_SIZE_STR \"200KB\""),
    ("N11.3 a limit of 200 KiB", WO,
     "#define MAX_FILE_SIZE   (2000*1024)\n", "#define MAX_FILE_SIZE   (200*1024)\n"),
    # N10: the health gate
    ("project bits ignored", OH,
     "    s_required |= project_bits;\n", "    (void)project_bits;\n"),
    ("project bits after the start taken", OH,
     "    if (s_health_group != NULL)\n    {\n        return ESP_ERR_INVALID_STATE;\n    }\n    if (project_bits == 0",
     "    if (project_bits == 0"),
    ("component bits taken as project bits", OH,
     "(project_bits & ~(EventBits_t)OTA_HEALTH_PROJECT_BITS) != 0", "0"),
    ("gate waits for its own bits only", OH,
     "    const EventBits_t need = s_required;\n", "    const EventBits_t need = OTA_HEALTH_ALL;\n"),
    ("gate task core not passed", OH,
     "NULL, 4, NULL,\n                            web_ota_core());",
     "NULL, 4, NULL,\n                            tskNO_AFFINITY);"),
    ("fault hook not applied", OH,
     "        bits = ota_health_fault_inject_suppress(bits);\n", "        (void)0;\n"),
    ("early reports dropped", OH,
     "        s_pending_bits |= bits;\n", "        (void)0;\n"),
    # N4: Wi-Fi
    ("driver configuration in flash", WN,
     "esp_wifi_set_storage(WIFI_STORAGE_RAM)", "esp_wifi_set_storage(WIFI_STORAGE_FLASH)"),
    ("STA security ignored", WN,
     "    wifi_config_sta.sta.threshold.authmode = settings->sta_auth_threshold;\n",
     "    wifi_config_sta.sta.threshold.authmode = WIFI_AUTH_WPA3_PSK;\n"),
    ("STA always on", WN, "     if(settings->sta_enabled)\n", "     if(1)\n"),
    ("power saving inverted", WN, "     if(settings->power_save)\n", "     if(!settings->power_save)\n"),
    ("host name not kept", WN,
     "esp_netif_set_hostname(sta_netif, s_hostname)", "esp_netif_set_hostname(sta_netif, settings->hostname)"),
    ("netmask from the address", WN,
     "esp_netif_str_to_ip4(settings->ap_netmask, &ipInfo.netmask)",
     "esp_netif_str_to_ip4(settings->ap_ip, &ipInfo.netmask)"),
    ("STA address not handed on", WN, "                 s_sta_got_ip(sta_ip);\n", "                 (void)sta_ip;\n"),
    ("connect task core not passed", WN,
     "&xwifi_handle, web_ota_core());", "&xwifi_handle, tskNO_AFFINITY);"),
    ("AP channel ignored", WN,
     "     wifi_config_ap.ap.channel = channel;\n", "     wifi_config_ap.ap.channel = 6;\n"),
    ("AP password not copied", WN,
     "     copy_field(wifi_config_ap.ap.password, sizeof(wifi_config_ap.ap.password),\n"
     "                settings->ap_password);\n", ""),
]


def long_path(p):
    p = os.path.abspath(p)
    if os.name == "nt" and not p.startswith("\\\\?\\"):
        return "\\\\?\\" + p
    return p


def remove_tree(p):
    """Remove `p`, clearing read-only flags and retrying, and say so when it
    can't (AGENTS.md "Removing scratch": never ignore_errors=True)."""
    def retry(func, path, _exc):
        try:
            os.chmod(path, stat.S_IWRITE)
            func(path)
        except OSError as e:
            print("could not remove %s: %s" % (path, e))
    if os.path.lexists(p):
        if sys.version_info >= (3, 12):
            shutil.rmtree(long_path(p), onexc=retry)
        else:
            shutil.rmtree(long_path(p), onerror=retry)
    if os.path.lexists(p):
        print("LEFT BEHIND: %s" % p)
        return False
    return True


def run(cmd, cwd):
    p = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE,
                       stderr=subprocess.STDOUT, text=True)
    return p.returncode, p.stdout


def score(cc, copy, out):
    """'pass', 'fail' or 'did not build', for the copy at `copy`: 'fail' if
    any of the unit binaries fails."""
    rc, _ = run(["make", "-s", "-C", UNIT, "CC=" + cc, "OUT=" + out, "all"], copy)
    if rc != 0:
        return "did not build"
    for b in BINS:
        rc, _ = run([os.path.join(out, b)], copy)
        if rc != 0:
            return "fail"
    return "pass"


def fresh_copy(run_dir):
    copy = os.path.join(run_dir, "copy")
    if not remove_tree(copy):
        sys.exit("the last mutant's copy is still there (above)")
    for d in COMPONENTS:
        shutil.copytree(os.path.join(ROOT, d), os.path.join(copy, d))
    return copy


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--only", help="comma-separated mutant numbers")
    ap.add_argument("--cc", default=os.environ.get("CC", "gcc"))
    a = ap.parse_args()
    only = None if not a.only else {int(n) for n in a.only.split(",")}

    run_dir = os.path.join(ROOT, "scratch", "web_ota-unit-mutants",
                           "%s_%d" % (time.strftime("%Y%m%dT%H%M%S"), os.getpid()))
    os.makedirs(run_dir)
    try:
        copy = fresh_copy(run_dir)
        clean = score(a.cc, copy, os.path.join(run_dir, "bin"))
        print("unmutated: %s" % clean)
        if clean != "pass":
            print("the unmutated build must pass before any mutant means anything")
            return 2
        ok = True
        for i, (name, f, old, new) in enumerate(MUTANTS):
            if only is not None and i not in only:
                continue
            copy = fresh_copy(run_dir)
            p = os.path.join(copy, f)
            with open(p, encoding="utf-8", newline="") as fh:
                s = fh.read()
            n = s.count(old)
            if n != 1:
                print("M%02d %-40s BAD MUTANT: its text occurs %d times" % (i, name, n))
                ok = False
                continue
            with open(p, "w", encoding="utf-8", newline="") as fh:
                fh.write(s.replace(old, new))
            verdict = score(a.cc, copy, os.path.join(run_dir, "bin"))
            killed = verdict == "fail"
            print("M%02d %-40s %s" % (i, name, "killed" if killed
                                      else "SURVIVED (" + verdict + ")"), flush=True)
            ok = ok and killed
        print("mutants: %d, %s" % (len(MUTANTS), "all killed" if ok else "NOT ALL KILLED"))
        return 0 if ok else 1
    finally:
        remove_tree(run_dir)


if __name__ == "__main__":
    sys.exit(main())
