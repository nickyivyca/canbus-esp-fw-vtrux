# vtrux/state_copy: one task's consistent copy of another task's state, on one
# core or two, with no lock (SPEC.md S1 to S10). A project takes it from git at
# a pinned tag of shared/main. It needs no board and no other vtrux component.
idf_component_register(SRCS "state_copy.c"
                       INCLUDE_DIRS "include"
                       REQUIRES esp_common freertos
                       PRIV_REQUIRES esp_timer)
