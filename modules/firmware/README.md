# Firmware Engineering

`engineering.firmware` builds an immutable Arduino ESP32 package and keeps every
physical operation behind a second, short-lived approval. `sindri build` may run
`build`; the generic Sindri tool runner deliberately refuses `run-approve` and
`restore-approve` because their manifest effect is `physical`.

The first adapter is locked to Arduino ESP32 `3.3.11`. Its input is
`firmware.sindri.yaml`; source paths must stay inside the compiled project input,
all Assets and libraries must have exact revisions, and compilation is offline.
The output manifest independently indexes the merged/application/partition BIN,
ELF, map, source lock, test contract and build report with byte size and SHA-256.

The controller contract is newline-delimited JSON with protocol
`sindri-fixture/1`. The host mock covers GPIO, PWM, functional ADC, I2C, SPI and
heartbeat tests. Real serial transport and restore remain fail-closed until the
exact ESP32-S3 and SuperMini board Assets have been inspected and locked.

Runtime jobs, device identities, full-flash backups and live logs are written
only below `runtime/firmware-jobs/`, which is ignored by Git.

Typical software-only flow:

```bash
npm run sindri -- tool run engineering.firmware validate -- --input firmware.sindri.yaml
npm run sindri -- tool run engineering.firmware build -- firmware.sindri.yaml --out artifacts/example/v1
npm run sindri -- tool run engineering.firmware device-status -- --role dut --vid 303a --pid 1001
```

`run-prepare` emits a short-lived nonce bound to both device fingerprints, the
merged firmware hash and the test-contract hash. `run-approve` is never accepted
by the generic tool runner. The direct module command currently accepts only the
mock adapter; a real adapter remains locked until both exact board Assets and the
generated `FT_*` pin map are verified. `restore-prepare` additionally requires a
full-flash backup path and matching SHA-256; restore approval remains fail-closed
until such a backup was created by a verified real run.

See [wiring.md](docs/wiring.md) for the staged connection contract.
