# ProMicro nRF52840 fixture controller

The intended Zephyr target is `promicro_nrf52840/nrf52840/uf2`, pinned to Zephyr
`v4.2.0`. Upstream labels this board unmaintained, so it is not enabled for a
physical run until `west build` and protocol regression tests pass locally for
the exact photographed SuperMini Asset. The authoritative protocol is
`sindri-fixture/1`; the host mock is currently the executable reference.

The checked-in CDC firmware implements `hello` and capability discovery. Every
pin-driving operation returns `PIN_MAP_UNCONFIRMED` until a generated board
overlay binds `FT_*` aliases from the confirmed Asset; this prevents a generic
ProMicro diagram from silently becoming a physical pin map.
