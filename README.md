# Boodskap for MicroPython

One file. Copy `boodskap.py` to your board (ESP32, ESP8266, Pico W) next to your `main.py`. (A second
one, `boodskap_update.py`, only for a board that takes new programs from your Space: see below.)

```python
import boodskap

thing = boodskap.connect("YOUR_SPACE_ADDRESS", "YOUR_THING_TOKEN")
thing.send({"temperature": 21.5})
```

Both values are on your Thing's page, under "Show the code". Connect to Wi-Fi first, the usual way
(`network.WLAN`). It uses `urequests`, which most MicroPython builds include.

## What `send` does for you

- **Keeps a small queue.** If the network is away, the message waits (20 by default; a board's memory is
  small) and goes out, in order, with the next `send`. `send` returns `True` when nothing waits any more.
  Call `thing.flush()` from your loop to try again without sending something new.
- **Backs off.** After a failure it waits before the next try, twice as long each time, up to a minute.
- **Stops at a limit.** When your plan's limit is reached it does not try again. It raises
  `boodskap.QuotaError`; `error.meter` names the limit.

```python
while True:
    try:
        thing.send({"temperature": read_sensor()})
    except boodskap.QuotaError as error:
        print("Limit reached:", error.meter)
    time.sleep(10)
```

## Doing what your Space asks

A button, switch or slider on a Board sends your Thing a command: a name, and sometimes a value.

```python
def do(command):
    if command.name == "pump":
        pump.value(command.value)

thing.on_command(do)
while True:
    thing.check()
    time.sleep(0.2)
```

A board does one thing at a time, so your loop calls `thing.check()`: it asks for commands (every two
seconds, however often you call it; `thing.on_command(do, every=0.5)` asks more often) and runs your
function for each one, in order. When your function returns, the Space is told it was done, and the Board
says "Done". If it raises, the Space is not told and `check` raises `boodskap.BoodskapError` saying why;
the next `check` carries on. A plain press has no value: `command.value` is `None`. A command sent while
your Thing was away arrives when it is back, for an hour. It needs the Thing's own token.

To get a command the moment it is sent, hold a connection open (MQTT; `umqtt.simple` must be on the
board): `thing.hold(MQTT_HOST, THING_NAME)`, with both copied from your Thing's page. `check` keeps the
connection alive, brings it back when it was lost, and asks as above meanwhile.

## Taking a new program from your Space

Your Space can send a new MicroPython program image to boards that already run (its Firmware screen).
Copy `boodskap_update.py` to the board as well, and give the board your Space's update key:

```python
thing.set_firmware("1.2.0")         # which program this one is
thing.on_update("YOUR_UPDATE_KEY")  # take the programs this Space signed
while True:
    thing.check()
    time.sleep(0.2)
```

The update arrives as the command `update`; `check` handles it and your `on_command` function does not
get it. In this order: it checks the signature (Ed25519, by your Space's key, over the Space, the
version and the file's SHA-256) before it fetches anything; fetches the file over HTTPS as this Thing;
writes it to the other program partition while working out its SHA-256; and only when that is the
signed one makes that partition the one to start, tells the Space "done" and restarts. A file signed by
another Space's key, or for another Space, is never fetched. When an update is not taken, the Space is
not told "done" and `check` raises `boodskap.BoodskapError` saying why. A board with no key, or one
that cannot be read, refuses every update.

`set_firmware` adds `firmware` to every message that is a dict, and `reboots`: how many times the
board has started, counted in the small file `boodskap-starts` (`set_firmware("1.2.0", starts=None)`
does not count).

What to know:

- **ESP32 only, with two program partitions.** It uses `esp32.Partition`, so the board needs a
  MicroPython build laid out for updates (two "ota" partitions). On any other board, and on an ESP32
  with one program partition, nothing is written and `check` raises saying the board cannot take
  updates. What is replaced is the MicroPython program image; your `.py` files on the board's file
  system stay as they are.
- **Checking the signature is slow.** It is written in plain Python with whole numbers, because
  MicroPython has no Ed25519: about 5,000 multiplications of 255-bit numbers. As an estimate, not a
  measurement: a few seconds on an ESP32, perhaps ten. Nothing else runs meanwhile.
- **A way back.** A new program is on trial until the Space accepted a message from it; then it is
  called good (`Partition.mark_app_valid_cancel_rollback()`). When 5 minutes of `check` go by without
  one, the board restarts without calling it good, and a boot loader built with rollback then starts
  the program before. Whether yours was built so depends on the MicroPython build; without it the new
  program stays. So call `on_update`, `send` and `check` in the new program too.

Apache-2.0.
