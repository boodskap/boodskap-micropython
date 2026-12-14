# SPDX-License-Identifier: Apache-2.0
# Boodskap for MicroPython. One file: copy it to your board.
#
#   import boodskap
#   thing = boodskap.connect(SPACE_ADDRESS, THING_TOKEN)
#   thing.send({"temperature": 21.5})
#
# `send` tries now. If the network is away the message waits in a small queue (20 by default, memory is
# small) and goes out, in order, with the next `send` or `flush`. Over quota it does not try again: it
# raises QuotaError, which names the limit.
#
# To do what your Space asks, give `on_command` a function and call `check` in your loop:
#
#   thing.on_command(lambda command: print(command.name, command.value))
#   while True:
#       thing.check()
#
# `check` asks every two seconds. To get a command the moment it is sent, hold a connection (MQTT, with
# `umqtt.simple`): `thing.hold(MQTT_HOST, THING_NAME)`, both from your Thing's page. While that
# connection is away, `check` asks as before.
#
# To take a new program your Space sends, copy boodskap_update.py to the board as well and call
# `thing.on_update(UPDATE_KEY)`: `check` then takes the command "update" itself (see that file).
# `thing.set_firmware("1.2.0")` says which program this one is, with every message.
#
# Apache-2.0.
try:
    import ujson as json
except ImportError:
    import json
try:
    import utime as time
except ImportError:
    import time
try:
    import urequests as requests
except ImportError:
    try:
        import requests
    except ImportError:
        requests = None  # give `connect` a `post` of your own

__version__ = "0.2.0"

# The one 429 that means "slow down and try again" and not "a limit of your plan is reached".
_SLOW_DOWN = "apiRequestsPerMinute"


class BoodskapError(Exception):
    def __init__(self, message, status=0):
        super().__init__(message)
        self.status = status


class QuotaError(BoodskapError):
    def __init__(self, problem):
        super().__init__(problem.get("detail") or "A limit is reached.", 429)
        self.meter = problem.get("meter", "")
        self.used = problem.get("used")
        self.limit = problem.get("limit")


def _ticks():
    return time.ticks_ms() if hasattr(time, "ticks_ms") else int(time.time() * 1000)


def _since(start):
    return time.ticks_diff(_ticks(), start) if hasattr(time, "ticks_diff") else _ticks() - start


def _random():
    try:
        import os
        return "".join("%02x" % byte for byte in os.urandom(8))
    except (ImportError, AttributeError, NotImplementedError):
        import random
        return "%08x%08x" % (random.getrandbits(32), random.getrandbits(32))


def _default_post(url, headers, body):
    if requests is None:
        raise OSError("no HTTP library: install urequests")
    answer = requests.post(url, headers=headers, data=body)
    try:
        return answer.status_code, answer.text
    finally:
        answer.close()


def _default_get(url, headers):
    if requests is None:
        raise OSError("no HTTP library: install urequests")
    answer = requests.get(url, headers=headers)
    try:
        return answer.status_code, answer.text
    finally:
        answer.close()


def _loaded(text):
    try:
        loaded = json.loads(text) if text else {}
    except ValueError:
        loaded = {}
    return loaded if isinstance(loaded, dict) else {}


class Command:
    """What the Space asks the Thing to do: a name, and sometimes a value (None when it is a plain press)."""

    def __init__(self, id, name, value=None):
        self.id = id
        self.name = name
        self.value = value


# How many commands already done are remembered, so one handed out again is not done twice. Memory is small.
_REMEMBERED = 16


class Thing:
    def __init__(self, address, token, queue_size=20, retry=1, max_retry=60, post=None, get=None):
        address = address.rstrip("/")
        if not (address.startswith("http://") or address.startswith("https://")) or "/v1/spaces/" not in address:
            raise ValueError("not a Space address: copy it from your Space")
        if not token:
            raise ValueError("a token is needed: the Thing's token, from its page")
        self._url = address + "/messages"
        self._commands_url = address + "/commands"
        self._auth = "Bearer " + token
        self._queue = []
        self._queue_size = queue_size
        self._retry = retry * 1000
        self._max_retry = max_retry * 1000
        self._wait = 0
        self._last_try = 0
        self._count = 0
        self._post = post or _default_post
        self._get = get or _default_get
        self._handler = None
        self._every = 2000
        self._ask_wait = 0
        self._asked = None
        self._last = None
        self._rows = []
        self._handled = []
        self._unanswered = []
        self._space = address.rsplit("/", 1)[1]
        self._token = token
        self._mqtt = None
        self._topic = None
        self._held = False
        self._held_wait = 0
        self._held_tried = None
        self._pinged = 0
        self._address = address
        self._update = None
        self._trial = None
        self._firmware = None
        self._reboots = None

    @property
    def pending(self):
        return len(self._queue)

    def send(self, values):
        """Queue a message and try to deliver everything waiting. True: nothing waits any more."""
        if self._firmware and isinstance(values, dict):
            values = dict(values)
            values.setdefault("firmware", self._firmware)
            if self._reboots:
                values.setdefault("reboots", self._reboots)
        body = values if isinstance(values, str) else json.dumps(values)
        self._count += 1
        # The same key on every try of this message, so it is never counted twice. Random, because a
        # counter starts again when the board restarts and a new message would be taken for an old one.
        key = "%s-%x" % (_random(), self._count)
        self._queue.append((key, body, isinstance(values, str)))
        if len(self._queue) > self._queue_size:
            self._queue.pop(0)  # the oldest goes; the newest readings matter most
        return self.flush()

    def flush(self):
        """Try to deliver what waits. Returns True when the queue is empty. Call it from your loop while offline."""
        if self._wait and _since(self._last_try) < self._wait:
            return not self._queue  # too soon after a failure: back off
        while self._queue:
            key, body, text = self._queue[0]
            headers = {"Authorization": self._auth, "Content-Type": "text/plain" if text else "application/json", "Idempotency-Key": key}
            self._last_try = _ticks()
            try:
                status, answer = self._post(self._url, headers, body)
            except OSError:
                status, answer = 0, ""
            if 200 <= status < 300:
                self._queue.pop(0)
                self._wait = 0
                if self._trial is not None:
                    # The Space accepted a message from the new program: it stays.
                    self._trial = None
                    self._update.end_trial(True)
                continue
            problem = _loaded(answer)
            if status == 429 and problem.get("meter") and problem.get("meter") != _SLOW_DOWN:
                # Over quota: nothing that waits would get in either. Drop it all and say which limit.
                self._queue = []
                self._wait = 0
                raise QuotaError(problem)
            if status == 0 or status == 408 or status == 429 or status >= 500:
                # Worth trying later: wait, twice as long each time.
                self._wait = min(self._max_retry, self._wait * 2 if self._wait else self._retry)
                return False
            self._queue.pop(0)  # the API will never take this one
            self._wait = 0
            raise BoodskapError(problem.get("detail") or problem.get("title") or "refused: %d" % status, status)
        return True

    def on_command(self, handler, every=2):
        """Do what the Space asks: `handler(command)` is called from `check` for each command, in order.
        `command.name`, and `command.value` (None for a plain press). `on_command(None)` stops listening."""
        self._handler = handler
        self._every = int(every * 1000)
        self._ask_wait = 0
        self._asked = None

    def set_firmware(self, version, starts="boodskap-starts"):
        """Say which program this is, for example "1.2.0": it goes out as "firmware" with every message
        that is a dict, so the Space sees which program a board runs. With it goes "reboots", how many
        times the board has started, counted in the file `starts` (None: not counted)."""
        self._firmware = version
        self._reboots = None
        if not starts:
            return
        try:
            try:
                with open(starts) as kept:
                    count = int(kept.read() or 0)
            except (OSError, ValueError):
                count = 0
            with open(starts, "w") as kept:
                kept.write(str(count + 1))
            self._reboots = count + 1
        except OSError:
            pass  # nowhere to keep it

    def on_update(self, public_key, fetch=None):
        """Take a new program when the Space sends one: `check` then handles the command "update"
        itself, and your function does not get it. `public_key`: the Space's update key (44 signs),
        from its Firmware screen. Only a program signed with that Space's key, for that Space, is
        fetched, written to the other partition and started. Needs boodskap_update.py on the board.
        When an update is not taken the Space is not told "done" and `check` raises BoodskapError
        saying why. `fetch`: a way of your own to get the file, `fetch(url, headers)` giving
        `(status, read, close)`."""
        import boodskap_update

        self._update = boodskap_update.Updater(self._address, self._auth, self._space, public_key, fetch)
        # A program an update wrote is on trial until the Space accepted a message from it.
        self._trial = _ticks() if self._update.on_trial() else None
        self._ask_wait = 0
        self._asked = None

    def hold(self, host, thing, port=8883, client=None):
        """Hold a connection open (MQTT), so a command arrives the moment it is sent. `host`: where Things
        connect over MQTT, and `thing`: this Thing's name, both from its page. `check` keeps it alive,
        brings it back when it is lost, and asks over HTTP meanwhile. `client`: an MQTT client of your
        own, shaped like `umqtt.simple.MQTTClient`."""
        self._topic = "spaces/%s/things/%s" % (self._space, thing)
        if client is None:
            from umqtt.simple import MQTTClient

            client = MQTTClient("%s-%s" % (self._space, thing), host, port, "%s/%s" % (self._space, thing), self._token, 60, port != 1883)
        self._mqtt = client
        self._held = False
        self._held_wait = 0
        self._held_tried = None

    def _arrived(self, topic, message):
        if isinstance(message, (bytes, bytearray)):
            message = bytes(message).decode()
        row = _loaded(message)
        if row.get("id"):
            self._rows.append(row)

    def _hear(self):
        # The held connection: bring it back when it is lost (less often each time), then take what came.
        if not self._held:
            if self._held_tried is not None and _since(self._held_tried) < self._held_wait:
                return
            self._held_tried = _ticks()
            try:
                self._mqtt.set_callback(self._arrived)
                self._mqtt.connect()
                # QoS 1: the broker keeps a command until this Thing has it.
                self._mqtt.subscribe(self._topic + "/commands", 1)
            except Exception:
                self._held_wait = min(self._max_retry, max(self._held_wait, self._retry) * 2)
                return
            self._held = True
            self._held_wait = 0
            self._pinged = _ticks()
        try:
            if _since(self._pinged) > 30000:
                self._pinged = _ticks()
                self._mqtt.ping()
            self._mqtt.check_msg()
        except Exception:
            self._held = False

    def check(self):
        """Do the commands that came, and ask for more, at most every `every` seconds, unless a connection
        is held (`hold`). Call it from your loop. Returns how many were done. When your function raises,
        the Space is not told the command was done and this raises BoodskapError saying why; the next
        `check` carries on with the next command. With a wrong token it raises once and stops asking."""
        if self._trial is not None and _since(self._trial) > 300000:
            # Five minutes, and the Space accepted nothing from the new program: start again without
            # calling it good, so the boot loader goes back to the one before.
            self._trial = None
            self._update.end_trial(False)
        if self._handler is None and self._update is None:
            return 0
        if self._mqtt is not None:
            self._hear()
        if not self._rows and self._held:
            self._answer()
            return 0
        if not self._rows:
            if self._asked is not None and _since(self._asked) < self._ask_wait:
                return 0
            self._asked = _ticks()
            self._answer()
            try:
                status, answer = self._get(self._commands_url + ("?after=" + self._last if self._last else ""), {"Authorization": self._auth})
            except OSError:
                status, answer = 0, ""
            if status in (401, 403, 404):
                # A wrong token, no such Space: this will never work, so stop asking.
                self._handler = None
                self._update = None
                problem = _loaded(answer)
                raise BoodskapError(problem.get("detail") or problem.get("title") or "refused: %d" % status, status)
            rows = _loaded(answer).get("data") if 200 <= status < 300 else None
            if not isinstance(rows, list):
                # The network is away: ask again, less often, until it is back.
                self._ask_wait = min(self._max_retry, max(self._ask_wait or self._every, self._retry) * 2)
                return 0
            self._ask_wait = self._every
            self._rows = rows
        done = 0
        while self._rows:
            row = self._rows.pop(0)
            if not isinstance(row, dict) or not row.get("id"):
                continue
            self._last = row["id"]
            # The API hands a command out again when it did not hear the answer: it is not done twice.
            if self._last in self._handled:
                continue
            self._handled.append(self._last)
            if len(self._handled) > _REMEMBERED:
                self._handled.pop(0)
            if self._update is not None and row.get("name") == "update":
                try:
                    self._update.take(row.get("value"))
                except BoodskapError as why:
                    raise BoodskapError("The update was not taken: %s" % why, why.status)
                # The new program is the one to start: the Space is told, then the board starts again.
                # (Three tries: after the restart nobody remembers.)
                self._unanswered.append(self._last)
                for _ in range(3):
                    self._answer()
                    if not self._unanswered:
                        break
                self._update.restart()
                done += 1
                continue
            if self._handler is None:
                continue  # only updates are listened for
            try:
                self._handler(Command(self._last, row.get("name"), row.get("value")))
            except Exception as why:
                raise BoodskapError('The command "%s" was not done: %s' % (row.get("name"), why))
            self._unanswered.append(self._last)
            if len(self._unanswered) > _REMEMBERED:
                self._unanswered.pop(0)
            done += 1
        self._answer()
        return done

    def _answer(self):
        # Tell the Space what was done. Gone or too late: nothing more to say. Anything else: say it again next time.
        waiting, self._unanswered = self._unanswered, []
        for done in waiting:
            if self._held:
                # Over the held connection. Lost on the way: said again next time.
                try:
                    self._mqtt.publish(self._topic + "/acks", json.dumps({"command": done}))
                except Exception:
                    self._held = False
                    self._unanswered.append(done)
                continue
            try:
                status = self._post(self._commands_url + "/" + done + "/ack", {"Authorization": self._auth, "Content-Type": "application/json"}, "{}")[0]
            except OSError:
                status = 0
            if not (200 <= status < 300 or status == 404 or status == 409):
                self._unanswered.append(done)


def connect(address, token, **options):
    """Make a client from the Space address and a Thing token."""
    return Thing(address, token, **options)
