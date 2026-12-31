#!/usr/bin/env bash
# Build the spec 12.4 shim cases (nonode_test) on the host, against the
# implementor's harness in ../gen_inhibit_shim (not edited) and main/ as shipped,
# with the tester's layer linked over the driver calls. Run from this folder:
#   bash build.sh <out binary> [extra CFLAGS...]
# SPEC_BOARD names the board's configuration (spec 12.4 "Per board": a host row passes
# for both boards only if it ran on the configuration of each): wican_v3, the default,
# one core and twai_port's C3 register file; wican_pro, two cores and its S3 file, as
# the shim's shim_test_pro. The harness runs one thread at a time in both.
# Gen-inhibit tester, 2026-10-20; onto twai_port's host fake at port step 1b,
# 2026-10-31; the two boards 2026-12-29.
set -e
OUT=${1:?usage: build.sh <out binary> [extra CFLAGS...]}
shift
case "${SPEC_BOARD:-wican_v3}" in
    wican_v3) LL=twai_port_ll_esp32c3.c; CORES= ;;
    wican_pro) LL=twai_port_ll_esp32s3.c; CORES=-DSHIM_TWO_CORES=1 ;;
    *) echo "build.sh: SPEC_BOARD is '$SPEC_BOARD', not wican_v3 or wican_pro" >&2; exit 2 ;;
esac
# a mutant replaces one of these three (mutate.py)
LAYER=${SPEC_LAYER:-spec_layer.c}
TEST=${NN_TEST:-nonode_test.c}
JUDGE=${NN_JUDGE:-nonode_judge.c}
# engmon_test.c (2026-12-30) includes the inhibit's request handler, one function taken out of
# gi_wican.c as shipped: the rest of that file needs the stock web server's headers.
if [ "$TEST" = engmon_test.c ]; then
    HANDLER=$(realpath -m "$OUT").set_handler.h
    trap 'rm -f "$HANDLER"' EXIT
    sed -n '/^static esp_err_t gen_inhibit_set_handler(/,/^}/p' ../../firmware/main/gi_wican.c > "$HANDLER"
    [ "$(tail -1 "$HANDLER")" = "}" ] || { echo "build.sh: gen_inhibit_set_handler() is not in gi_wican.c" >&2; exit 2; }
    set -- "$@" "-DSET_HANDLER=\"$HANDLER\""
fi
CC=${CC:-gcc}
# The stock headers gen_inhibit.c includes (comm_server.h) are vtrux/wican's
# since port step 1a, and since port step 1b main/can.c is gone: the CAN code is
# vtrux/can_port and vtrux/twai_port, beside vtrux/wican in the same pinned
# shared checkout, and the TWAI driver is twai_port's one host fake there
# (twai_port T10). The checkout is found by the implementor's
# ../gen_inhibit_shim/wican_ref.py, or WICANDIR where it is elsewhere (a copy of
# the project folder, another machine).
WICANDIR=${WICANDIR:-$(${PYTHON:-python3} ../gen_inhibit_shim/wican_ref.py)}
SHARED=$WICANDIR/..
FAKE=$SHARED/twai_port/test
# Since stage (b) batch 2 (gen-inhibit/main db1bfeae) the core packs its diag frames
# through shared/diag and gen_inhibit.c reads its build id with diag_build_id(): the
# generated table, the pinned vtrux/diag's diag_pack.c and diag_build_id.c (on the
# shim's mock esp_app_desc.h), as ../diag_host/diag_host.py gives them, with its
# misfit wrapper over diag_pack_message(): a misfit the cases never take ends the
# run with exit 3 (spec 12.3 item 2). DIAGDIR overrides the pinned folder.
DIAGDIR=${DIAGDIR:-$(${PYTHON:-python3} -B ../diag_host/diag_host.py dir)}
DIAG_ARGS=$([ -n "$DIAGDIR" ] && ${PYTHON:-python3} -B ../diag_host/diag_host.py args --wrap --diag "$DIAGDIR")
[ -n "$DIAGDIR" ] && [ -n "$DIAG_ARGS" ] || { echo "build.sh: no pinned shared/diag (diag_host.py above)" >&2; exit 2; }
# The core's sources, one file per layer since 2026-12-28 (diag_host.py's CORE_C)
CORE_SRC=$(${PYTHON:-python3} -B ../diag_host/diag_host.py core ../../firmware/main) && [ -n "$CORE_SRC" ] ||
    { echo "build.sh: no whole core in ../../firmware/main (diag_host.py above)" >&2; exit 2; }
# The sources, include order and the install wrap are the shim's Makefile's
# (../gen_inhibit_shim/Makefile): its stand-ins first, then the fake's ESP-IDF
# TWAI headers, then the fake's minimal host stand-ins. shim_test.c is
# replaced by this folder's cases, judge and layer. The layer wraps five driver
# calls (spec_layer.c); shim_harness.c wraps twai_driver_install. Since
# 2026-11-26 the layer also wraps two register calls, for the withdrawn frame
# stuck in the controller (spec_layer.h); with no frame armed they pass through.
# Since 2026-12-29 the status page's copy goes through shared/state_copy (spec 11): the
# shim's page_copy.c is compiled in state_copy.c's place and includes it as shipped.
# By default it makes the copy at once, so a page read lets no virtual time pass.
$CC -std=c11 -O1 -g -Wall -Wextra -Wno-unused-parameter -Wno-unused-variable $CORES "$@" \
    -I. -I../gen_inhibit_shim -I../gen_inhibit_shim/mock -I../../firmware/main -I"$WICANDIR" \
    -I"$SHARED/can_port/include" -I"$SHARED/twai_port/include" \
    -I"$SHARED/state_copy" -I"$SHARED/state_copy/include" \
    -I"$FAKE" -I"$FAKE/include" -I"$FAKE/host" \
    -o "$OUT" "$TEST" "$JUDGE" "$LAYER" \
    ../gen_inhibit_shim/shim_harness.c ../gen_inhibit_shim/fake_can.c ../gen_inhibit_shim/fake_port.c \
    ../gen_inhibit_shim/page_copy.c \
    "$FAKE/twai_fake.c" \
    ../../firmware/main/gen_inhibit.c ../../firmware/main/gi_page.c ../../firmware/main/gi_inhibit_dev.c \
    $CORE_SRC ../../firmware/main/gi_sched.c \
    "$SHARED/can_port/can_port.c" "$SHARED/can_port/can_stock.c" \
    "$SHARED/twai_port/twai_port.c" "$SHARED/twai_port/$LL" \
    "$DIAGDIR/diag_build_id.c" $DIAG_ARGS \
    -pthread \
    -Wl,--wrap=twai_driver_install \
    -Wl,--wrap=twai_receive,--wrap=twai_get_status_info,--wrap=twai_read_alerts \
    -Wl,--wrap=twai_reconfigure_alerts,--wrap=twai_initiate_recovery \
    -Wl,--wrap=twai_ll_get_status,--wrap=twai_ll_set_cmd_abort_tx \
    -Wl,--wrap=twai_stop,--wrap=twai_driver_uninstall,--wrap=vTaskDelay
