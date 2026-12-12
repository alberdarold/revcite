# Example

[`versioned_qa.py`](versioned_qa.py) answers questions from an assembly manual that changes three times. It needs no
server and no model, and no network once the packages are installed: Qdrant runs in local mode, the clock is simulated, and the embeddings are a
stand-in. It uses a temporary folder and leaves nothing behind.

```bash
uv run python examples/versioned_qa.py
```

| Day | What happens |
|---|---|
| 0 | Rev.A is released: tighten the M8 bolts to 12 Nm |
| 10 | Rev.B is released: 14 Nm, in force from day 17 |
| 20 | Rev.C is released late: 15 Nm, and it should have applied from day 18 |

What it prints:

```text
Q: What torque for the M8 flange bolts?

day 0: current
    Tighten the M8 flange bolts to 12 Nm in a cross pattern.  [pump-housing.pdf Rev.A, p. 4]
day 10: current (Rev.B released, not yet in force)
    Tighten the M8 flange bolts to 12 Nm in a cross pattern.  [pump-housing.pdf Rev.A, p. 4]
day 10: as of day 20
    Tighten the M8 flange bolts to 14 Nm in a cross pattern.  [pump-housing.pdf Rev.B, p. 4]
day 17: current
    Tighten the M8 flange bolts to 14 Nm in a cross pattern.  [pump-housing.pdf Rev.B, p. 4]
day 19: current
    Tighten the M8 flange bolts to 14 Nm in a cross pattern.  [pump-housing.pdf Rev.B, p. 4]
day 20: current
    Tighten the M8 flange bolts to 15 Nm in a cross pattern.  [pump-housing.pdf Rev.C, p. 4]
day 20: what applied on day 19, as known now
    Tighten the M8 flange bolts to 15 Nm in a cross pattern.  [pump-housing.pdf Rev.C, p. 4]
day 20: what was answered on day 19
    Tighten the M8 flange bolts to 14 Nm in a cross pattern.  [pump-housing.pdf Rev.B, p. 4]
day 20: Rev.A by its label
    Tighten the M8 flange bolts to 12 Nm in a cross pattern.  [pump-housing.pdf Rev.A, p. 4]

The day-0 citation: revcite:manuals/pump-housing.pdf@1?at=1772438402002&rev=sha256%3A984e239c79de2f63f6221132f1b9b14545de28f194fc4cfb3c374299c1e991ca&label=Rev.A&unit=sha256%3A422954edca1a8a600f684dd1158529d65dae667320fca0cbd44e7dbc60f25ceb&key=bd04bdc6c23502b6a7c52ac9a4ffd96a#page=4&chunk=2
checked on day 20: superseded; now in force: Rev.C; cited text still present: False

Context for the day-20 answer (same page, same revision):
    Tighten the M8 flange bolts to 15 Nm in a cross pattern.
    Use a calibrated torque wrench and check each bolt twice.
```

## Use it with your own data

1. Replace `embed()` with your embedding model.
2. Replace `QdrantClient(location=":memory:")` with the address of your server.
3. Replace `ManualClock` with nothing: without `clock=`, the registry uses the real time.
4. Call `registry.recover([store])` when your application starts.

The [user guide](../docs/guide.md) explains each step.
