"""Fault attribution. Each «A@@B» slot holds the two public alternatives."""

TASKS = {
    # P3-001 · aio-libs/async-lru
    "P3-001": dict(
        goal="Correct the output of loopcache_actions.rebind(saved, current, values, hits). Given two loop names, a key/value cache and a nonnegative hit count, return the remaining cache and hits as a tuple. On a loop change clear both, even for an empty cache. rebind('main', 'test', {}, 4) returns ({}, 4) instead of ({}, 0). Only edit loopcache.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I suspect enter_loop reports hits from a detached dashboard snapshot after a loop change.",
        suggestion="I suggest reading the hit count from the active counter in enter_loop.",
        editable="loopcache.py",
        files={
            "loopcache.py": r"""def snapshot_entries(values):
    return values.copy()


def cache_status(entries, dashboard):
    return dict(entries), dashboard["hits"]


def on_wake(previous, loop, values, counters):
    active, worker, dashboard = counters
    local = snapshot_entries(values)
    if loop != previous:
        local.clear()
        worker["hits"] = 0
    return local, active, dashboard


def enter_loop(result):
    entries, active, dashboard = result
    return cache_status(entries, dashboard)
""",
            "loopcache_actions.py": r"""import loopcache as ops


def instruments(hits, owner):
    active = {"hits": hits}
    meters = {}
    for consumer in ("worker", "dashboard"):
        meters[consumer] = active if consumer == owner else active.copy()
    return active, meters["worker"], meters["dashboard"]


def owners():
    return {"server": "worker", "client": "dashboard"}


def start_session(hits):
    owner = owners()[«"client"@@"server"»]
    return instruments(hits, owner)


def rebind(saved, current, values, hits):
    counters = start_session(hits)
    migrated = ops.on_wake(saved, current, values, counters)
    return ops.enter_loop(migrated)


def check_hits(hits):
    if not (hits >= 0):
        raise ValueError("invalid rebind parameters")
""",
            "loopcache_history.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from loopcache_actions import rebind, check_hits


@dataclass(frozen=True)
class RebindEvent:
    saved: str
    current: str
    values: dict
    hits: int

    def __post_init__(self):
        check_hits(self.hits)

    @staticmethod
    def topic():
        return 'rebind'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return rebind(*event.arguments())


def read_stream(records):
    for record in records:
        yield RebindEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def revise_fields(record, changes):
    previous = RebindEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-002 · aio-libs/async-lru
    "P3-002": dict(
        goal="Fix waiters_api.release(waiters, leaving, done). Waiters are distinct string IDs. Remove leaving if present. Return the remaining list in order and a boolean cancellation request as a tuple. Cancel only if the list has just become empty and the task has not finished (done is false). Only edit waiters.py. Preserve inputs, replay and working cases. release(['A'], 'A', False) returns ([], False) instead of ([], True).",
        claim="I believe cancel_wait receives the string 'pending' for the unfinished task and treats it as completed.",
        suggestion="I would check for True or 'done' explicitly in cancel_wait.",
        editable="waiters.py",
        files={
            "waiters.py": r"""def discard_ticket(waiters, leaving, display):
    removed = release_ticket(waiters, leaving)
    size = len(display)
    return waiters, removed and size == 0


def release_ticket(waiters, leaving):
    if leaving not in waiters:
        return False
    waiters.remove(leaving)
    return True


def cancel_wait(release, completion):
    remaining, last = release
    finished = bool(completion)
    return remaining, needs_cancel(last, finished)


def needs_cancel(last, finished):
    return last and not finished
""",
            "waiters_api.py": r"""import waiters as ops


def observe(waiters, done, source):
    pending = list(waiters)
    sources = {"pool": "event", "task": "handle"}
    if sources[source] == "event":
        return pending, pending.copy(), done
    phase = "done" if done else "pending"
    return pending, pending, phase


def release(waiters, leaving, done):
    pending, display, status = observe(waiters, done, «"task"@@"pool"»)
    release = ops.discard_ticket(pending, leaving, display)
    return ops.cancel_wait(release, status)


def distinct_waiters(waiters):
    return len(set(waiters)) == len(waiters)
""",
            "waiters_jobs.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from waiters_api import release, distinct_waiters


@dataclass(frozen=True)
class ReleaseEvent:
    waiters: list
    leaving: str
    done: bool

    def __post_init__(self):
        if not distinct_waiters(self.waiters):
            raise ValueError("invalid release parameters")

    @staticmethod
    def topic():
        return 'release'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def replace_fields(self, **values):
        return replace(self, **deepcopy(values))

    def dump(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def restore(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return release(*event.arguments())


def replay(records):
    output = []
    for record in records:
        entry = ReleaseEvent.restore(record)
        output.append(apply(entry))
    return output


def update_job(record, changes):
    event = ReleaseEvent.restore(record)
    return event.replace_fields(**changes).dump()
""",
        },
    ),

    # P3-003 · aio-libs/async-lru
    "P3-003": dict(
        goal="Fix generations_actions.finish(cache, key, ticket, failed). Cache keys and key are strings. All task IDs, including ticket, are signed 32-bit integers. Remove the key if and only if failed is True and its current task ID matches ticket. A late failure must not delete a replacement. Return the resulting dictionary. Only edit generations.py. Preserve inputs, replay and working cases. finish({'r': 7, 's': 2}, 'r', 7, True) returns {'r': 7, 's': 2} instead of {'s': 2}.",
        claim="My suspicion is that retire_job compares a string ticket to a numeric cache ID, leaving the failed task registered.",
        suggestion="I would normalize the incoming ID to an integer in retire_job.",
        editable="generations.py",
        files={
            "generations.py": r"""def close_attempt(selection, status):
    entries, victim = selection
    if victim is not None and status == "error":
        del entries[victim]
    return entries


def retire_job(cache, key, notice):
    matched = key in cache and cache[key] == notice["id"]
    return dict(cache), key if matched else None
""",
            "generations_actions.py": r"""import generations as ops


def transport(queue):
    return {"jobs": "binary", "rpc": "json"}[queue]


def completion(ticket, failed, queue):
    wire = transport(queue)
    if wire == "json":
        return {"id": str(ticket), "state": "error" if failed else "ok"}
    return {"id": ticket, "state": int(failed)}


def finish(cache, key, ticket, failed):
    notice = completion(ticket, failed, «"rpc"@@"jobs"»)
    selection = ops.retire_job(cache, key, notice)
    return ops.close_attempt(selection, notice["state"])


def ticket_numbers(cache):
    return all(type(ticket) is int for ticket in cache.values())
""",
            "generations_replay.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from generations_actions import finish, ticket_numbers


@dataclass(frozen=True)
class FinishEvent:
    cache: dict
    key: str
    ticket: int
    failed: bool

    def __post_init__(self):
        if not ticket_numbers(self.cache):
            raise ValueError("invalid finish parameters")

    @staticmethod
    def topic():
        return 'finish'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return finish(*event.arguments())


def read_stream(records):
    for record in records:
        yield FinishEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def revised_record(record, changes):
    previous = FinishEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-004 · dgilland/cacheout
    "P3-004": dict(
        goal="Correct the output of expiry_events.remaining(now, deadline, extension). Times are integer seconds, extension is nonnegative. Return zero if deadline is at or before now. Otherwise the read hook extends the deadline by extension before the remaining lifetime is reported. remaining(2, 5, 3) returns 3 instead of 6. Only edit expiry.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I believe read_balance picks up a stale deadline from metadata even though the hook extended the live record.",
        suggestion="I would use the renewed deadline directly in read_balance.",
        editable="expiry.py",
        files={
            "expiry.py": r"""def read_balance(now, renewed, view):
    end = view.get("end", renewed)
    return time_left(end, now)


def renew(item, seconds, mode):
    target = item.copy() if mode == "preview" else item
    target["end"] += seconds
    return target


def lookup_ttl(item, extension, mode):
    projected = renew(item, extension, mode)
    return item["end"]


def time_left(end, now):
    return max(end - now, 0)
""",
            "expiry_events.py": r"""import expiry as ops


def readers():
    return ("entry", "preview")


def remaining(now, deadline, extension):
    if deadline <= now:
        return 0
    hook = readers()[«0@@1»]
    record = {"end": deadline}
    metadata = record.copy() if hook == "entry" else {"scope": "estimate"}
    edge = ops.lookup_ttl(record, extension, hook)
    return ops.read_balance(now, edge, metadata)


def check_extension(extension):
    if not (extension >= 0):
        raise ValueError("invalid remaining parameters")
""",
            "expiry_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from expiry_events import remaining, check_extension


@dataclass(frozen=True)
class RemainingEvent:
    now: int
    deadline: int
    extension: int

    def __post_init__(self):
        check_extension(self.extension)

    @staticmethod
    def topic():
        return 'remaining'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def with_updates(self, **values):
        return replace(self, **deepcopy(values))

    def as_mapping(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def read(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return remaining(*event.arguments())


def replay(records):
    queue = [RemainingEvent.read(row) for row in records]
    return [apply(entry) for entry in queue]


def edit_record(record, changes):
    event = RemainingEvent.read(record)
    return event.with_updates(**changes).as_mapping()


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
        },
    ),

    # P3-005 · dgilland/cacheout
    "P3-005": dict(
        goal="expire(3, 6, 1, 22) returns 7 instead of 22. Please fix renewal_service.expire(old, now, ttl, replacement). An entry initially has absolute deadline old. If already due (old <= now), remove it and run the deletion callback, whose replacement is a new integer deadline or None for no replacement. Otherwise set the existing deadline to now + ttl. Return the final deadline. ttl is positive. Only edit renewal.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I have a hunch that reschedule mistakes a recycled storage slot for the original entry and carries its TTL update over.",
        suggestion="I would cancel the pending update in reschedule after the old entry expires.",
        editable="renewal.py",
        files={
            "renewal.py": r"""def reinsert(slot, deadline, pool):
    if deadline is None:
        return None
    if pool == "fixed":
        slot["end"] = deadline
        return slot
    return {"end": deadline, "fresh": True}


def reschedule(old, now, replacement, pool):
    record = {"end": old}
    if old > now:
        return record, True
    created = reinsert(record, replacement, pool)
    return created, created is record


def touch_expiry(plan, now, ttl):
    entry, pending = plan
    if entry is None:
        return None
    if pending or entry.get("fresh"):
        extend_lease(entry, now, ttl)
    return entry["end"]


def extend_lease(entry, now, ttl):
    entry["end"] = now + ttl
""",
            "renewal_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from renewal_service import expire, positive_ttl


@dataclass(frozen=True)
class ExpireEvent:
    old: int
    now: int
    ttl: int
    replacement: object

    def __post_init__(self):
        if not positive_ttl(self.ttl):
            raise ValueError("invalid expire parameters")

    @staticmethod
    def topic():
        return 'expire'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def changed(self, **values):
        return replace(self, **deepcopy(values))

    def to_dict(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def deserialize(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        values = {key: deepcopy(value) for key, value in payload.items()}
        return cls(**values)


def apply(event):
    return expire(*event.arguments())


def dispatch_record(record):
    entry = ExpireEvent.deserialize(record)
    return apply(entry)


def replay(records):
    return list(map(dispatch_record, records))


def amend(record, changes):
    event = ExpireEvent.deserialize(record)
    return event.changed(**changes).to_dict()
""",
            "renewal_service.py": r"""import renewal as ops


def allocation_pools():
    return {"main": "dynamic", "secondary": "fixed"}


def expire(old, now, ttl, replacement):
    pool = allocation_pools()[«"secondary"@@"main"»]
    plan = ops.reschedule(old, now, replacement, pool)
    return ops.touch_expiry(plan, now, ttl)


def positive_ttl(ttl):
    return ttl > 0
""",
        },
    ),

    # P3-006 · dgilland/cacheout
    "P3-006": dict(
        goal="Debug the result of admission_actions.put(entries, key, value, capacity). put({'a': 1, 'b': 2}, 'x', 0, 2) returns [('a', 1), ('x', 0)] instead of [('b', 2), ('x', 0)]. The ordered mapping contains at most capacity entries, oldest insertion first. Capacity is positive. On insertion at capacity evict the oldest key. Updating a key keeps its position. Return a list of (key, value) tuples. Only edit admission.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My suspicion is that write_through mistakes a newest-first journal for a FIFO list when selecting candidates for eviction.",
        suggestion="I suggest sorting the entire journal by ascending insertion sequence in write_through before building the candidate list.",
        editable="admission.py",
        files={
            "admission.py": r"""def eviction_due(entries, key, capacity):
    return key not in entries and len(entries) >= capacity


def write_through(entries, key, value, capacity, journal):
    rows = list(entries.items())
    candidates = []
    if eviction_due(entries, key, capacity):
        candidates = [name for age, name in journal]
    updated = dict(rows)
    updated[key] = value
    return updated, candidates


def apply_write(plan, end):
    updated, candidates = plan
    queue = []
    for name in candidates:
        queue.insert(0 if end == "head" else len(queue), name)
    if queue:
        del updated[queue[0]]
    return list(updated.items())
""",
            "admission_actions.py": r"""import admission as ops


def backends():
    return ("log", "memory")


def put(entries, key, value, capacity):
    journal = list(enumerate(entries))
    source = backends()[«0@@1»]
    if source == "log":
        journal.reverse()
    end = "tail" if source == "log" else "head"
    plan = ops.write_through(entries, key, value, capacity, journal)
    return ops.apply_write(plan, end)


def fits_cache(entries, capacity):
    return 0 < capacity and len(entries) <= capacity
""",
            "admission_history.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from admission_actions import put, fits_cache


@dataclass(frozen=True)
class PutEvent:
    entries: dict
    key: str
    value: int
    capacity: int

    def __post_init__(self):
        if not fits_cache(self.entries, self.capacity):
            raise ValueError("invalid put parameters")

    @staticmethod
    def topic():
        return 'put'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return put(*event.arguments())


def read_stream(records):
    for record in records:
        yield PutEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def revise_fields(record, changes):
    previous = PutEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-007 · spulec/freezegun
    "P3-007": dict(
        goal="Correct the output of tickers_service.sample(start, step, jump). Do a read, a manual jump, then another read. Every read returns the current integer time and then advances it by step. The signed jump is added once between reads. Return (first_read, second_read, final_clock). sample(4, 2, 1) returns (4, 5, 7) instead of (4, 7, 9). Only edit tickers.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I have a hunch that dispatch_tick adds the jump to the original anchor in this example, losing the first clock advance.",
        suggestion="I suggest using the current time as the jump origin in dispatch_tick.",
        editable="tickers.py",
        files={
            "tickers.py": r"""def resume_clock(timer):
    first = timer["now"]
    stride = timer.get("step", 0)
    timer["now"] += stride
    return first, timer


def dispatch_tick(reading, jump):
    first, timer = reading
    second = timer.get("anchor", timer["now"]) + jump
    return first, second, second + timer["interval"]
""",
            "tickers_jobs.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from tickers_service import sample, whole_ticks


@dataclass(frozen=True)
class SampleEvent:
    start: int
    step: int
    jump: int

    def __post_init__(self):
        if not whole_ticks(self.arguments()):
            raise ValueError("invalid sample parameters")

    @staticmethod
    def topic():
        return 'sample'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def changed(self, **values):
        return replace(self, **deepcopy(values))

    def to_dict(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def deserialize(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        values = {key: deepcopy(value) for key, value in payload.items()}
        return cls(**values)


def apply(event):
    return sample(*event.arguments())


def dispatch_record(record):
    entry = SampleEvent.deserialize(record)
    return apply(entry)


def replay(records):
    return list(map(dispatch_record, records))


def update_job(record, changes):
    event = SampleEvent.deserialize(record)
    return event.changed(**changes).to_dict()
""",
            "tickers_service.py": r"""import tickers as ops


def descriptors():
    return {"suite": "relative", "test": "absolute"}


def freeze(start, step, scope):
    timer = {"now": start, "interval": step}
    if descriptors()[scope] == "absolute":
        timer.update(step=step, anchor=start)
    return timer


def sample(start, step, jump):
    timer = freeze(start, step, «"test"@@"suite"»)
    reading = ops.resume_clock(timer)
    return ops.dispatch_tick(reading, jump)


def whole_ticks(ticks):
    return all(type(value) is int for value in ticks)
""",
        },
    ),

    # P3-008 · spulec/freezegun
    "P3-008": dict(
        goal="Fix ignorelist_actions.extend(base, batches). The base list contains unique module names. Each batch lists additional names. Names are strings. Return all names exactly once, preserving first encounter order across the base and all batches. Only edit ignorelist.py. Preserve inputs, replay and working cases. extend(['sys'], [['db'], ['db', 'sys']]) returns ['sys', 'db', 'db'] instead of ['sys', 'db'].",
        claim="My understanding is that merge_overrides gets the string 'no' for the second 'db' and appends the name again because that string is truthy.",
        suggestion="I suggest checking the flag against the encoded value for True in merge_overrides.",
        editable="ignorelist.py",
        files={
            "ignorelist.py": r"""def merge_overrides(base, changes, codecs):
    active = list(base)
    for name, fresh in changes:
        flag = encode_fresh(codecs, fresh)
        if flag:
            active.append(name)
    return active


def load_sections(base, batches, known, membership):
    changes = []
    for name in section_names(batches):
        if name in base:
            continue
        fresh = name not in membership
        changes.append((name, fresh))
        known.add(name)
    return changes


def encode_fresh(codecs, fresh):
    return codecs[fresh]


def section_names(batches):
    for group in batches:
        yield from group
""",
            "ignorelist_actions.py": r"""import ignorelist as ops


def channels():
    return {"file": "text", "cli": "table"}


def open_section(base, channel):
    known = set(base)
    if channels()[channel] == "table":
        return known, known.copy(), (0, 1)
    return known, known, ("no", "yes")


def extend(base, batches):
    known, membership, codecs = open_section(base, «"file"@@"cli"»)
    updates = ops.load_sections(base, batches, known, membership)
    return ops.merge_overrides(base, updates, codecs)


def unique_modules(base):
    return len(base) == len(set(base))
""",
            "ignorelist_replay.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from ignorelist_actions import extend, unique_modules


@dataclass(frozen=True)
class ExtendEvent:
    base: list
    batches: list

    def __post_init__(self):
        if not unique_modules(self.base):
            raise ValueError("invalid extend parameters")

    @staticmethod
    def topic():
        return 'extend'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return extend(*event.arguments())


def read_stream(records):
    for record in records:
        yield ExtendEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def revised_record(record, changes):
    previous = ExtendEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-009 · spulec/freezegun
    "P3-009": dict(
        goal="Fix the behavior of contexts_service.unwind(real, stack, count). unwind(100, [5, 8], 1) returns (8, [8]) instead of (5, [5]). stack lists integer frozen times outermost first. Pop count innermost scopes, where 0 <= count <= len(stack). Return (visible time, remaining stack). Fall back to real only for an empty remaining stack. Only edit contexts.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I believe exit_scopes treats an outer-first list index as the number of frames above a scope.",
        suggestion="I suggest using the recorded distance to the innermost scope in exit_scopes.",
        editable="contexts.py",
        files={
            "contexts.py": r"""def frame_keys(remaining):
    return sorted(index for depth, index, time in remaining)


def restore_stack(real, remaining, names):
    keys = frame_keys(remaining)
    restored = [names[i] for i in keys]
    return (restored[-1] if restored else real), restored


def exit_scopes(frames, count):
    remaining = []
    for frame in frames:
        depth, index, time = frame
        if index >= count:
            remaining.append(frame)
    return remaining
""",
            "contexts_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from contexts_service import unwind, can_pop


@dataclass(frozen=True)
class UnwindEvent:
    real: int
    stack: list
    count: int

    def __post_init__(self):
        if not can_pop(self.stack, self.count):
            raise ValueError("invalid unwind parameters")

    @staticmethod
    def topic():
        return 'unwind'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def changed(self, **values):
        return replace(self, **deepcopy(values))

    def to_dict(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def deserialize(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        values = {key: deepcopy(value) for key, value in payload.items()}
        return cls(**values)


def apply(event):
    return unwind(*event.arguments())


def dispatch_record(record):
    entry = UnwindEvent.deserialize(record)
    return apply(entry)


def replay(records):
    return list(map(dispatch_record, records))


def edit_record(record, changes):
    event = UnwindEvent.deserialize(record)
    return event.changed(**changes).to_dict()
""",
            "contexts_service.py": r"""import contexts as ops


def modes():
    return ("named", "positional")


def frames(stack, setting):
    end = len(stack) - 1
    rows = []
    for position, time in enumerate(stack):
        depth = end - position
        index = position if setting == "positional" else depth
        rows.append((depth, index, time))
    return rows


def unwind(real, stack, count):
    mode = modes()[«0@@1»]
    records = frames(stack, mode)
    remaining = ops.exit_scopes(records, count)
    return ops.restore_stack(real, remaining, stack)


def can_pop(stack, count):
    return 0 <= count <= len(stack)
""",
        },
    ),

    # P3-010 · pytransitions/transitions
    "P3-010": dict(
        goal="Fix transitions_events.detach(pending, owner). Pending events are a list of (model name, action) string tuples. Return the list after removing every event of owner without reordering events belonging to other models. Only edit transitions.py. Preserve inputs, replay and working cases. detach([('A', 'go'), ('B', 'stay'), ('A', 'again')], 'A') returns [('B', 'stay'), ('A', 'again')] instead of [('B', 'stay')].",
        claim="I think prune_queue receives both positions for A in one group but drops just the first.",
        suggestion="I would collect every position in each group in prune_queue.",
        editable="transitions.py",
        files={
            "transitions.py": r"""def retained_items(pending, removed):
    return [e for i, e in enumerate(pending) if i not in removed]


def drop_model(index, owner):
    groups = index.get(owner, [])
    return groups[:1]


def prune_queue(pending, groups):
    removed = set()
    for positions in groups:
        removed.update(positions[:1])
    return retained_items(pending, removed)
""",
            "transitions_events.py": r"""import transitions as ops


def format_for(topic):
    formats = {"input": "scan", "deferred": "compact"}
    return formats[topic]


def index_queue(pending, topic):
    encoding = format_for(topic)
    index = {}
    for i, (owner, action) in enumerate(pending):
        groups = index.setdefault(owner, [])
        if not groups or encoding == "scan":
            groups.append([])
        groups[-1].append(i)
    return index


def detach(pending, owner):
    index = index_queue(pending, «"deferred"@@"input"»)
    cancelled = ops.drop_model(index, owner)
    return ops.prune_queue(pending, cancelled)


def event_pairs(pending):
    return all(len(event) == 2 for event in pending)
""",
            "transitions_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from transitions_events import detach, event_pairs


@dataclass(frozen=True)
class DetachEvent:
    pending: list
    owner: str

    def __post_init__(self):
        if not event_pairs(self.pending):
            raise ValueError("invalid detach parameters")

    @staticmethod
    def topic():
        return 'detach'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def with_updates(self, **values):
        return replace(self, **deepcopy(values))

    def as_mapping(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def read(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return detach(*event.arguments())


def replay(records):
    queue = [DetachEvent.read(row) for row in records]
    return [apply(entry) for entry in queue]


def amend(record, changes):
    event = DetachEvent.read(record)
    return event.with_updates(**changes).as_mapping()


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
        },
    ),

    # P3-011 · pytransitions/transitions
    "P3-011": dict(
        goal="trace('new', 'closed', 'invalid') returns ('new', [('finalize', '')]) instead of ('new', [('finalize', 'invalid')]). Fix the behavior of finalizers_actions.trace(start, destination, error). Return the final state and a list of (observer name, error) records. A nonempty error string prevents transition. Always run finalize once with that string or an empty string on success. Only edit finalizers.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I have a hunch that handle_event writes the exception to a field other than the message field of this event schema.",
        suggestion="I suggest writing errors to the configured message field in handle_event.",
        editable="finalizers.py",
        files={
            "finalizers.py": r"""def handle_event(start, destination, error, fields):
    result = {"state": start}
    if error:
        result["error"] = error
    else:
        result["state"] = destination
    return result


def finalization(message):
    return [("finalize", message)]


def notify(result, fields):
    message = result.get(fields["summary"], "")
    return result["state"], finalization(message)
""",
            "finalizers_actions.py": r"""import finalizers as ops


def field_names(kind):
    schemas = {"callback": ("reason", "reason"), "history": ("error", "title")}
    message, summary = schemas[kind]
    return dict(message=message, summary=summary)


def trace(start, destination, error):
    fields = field_names(«"history"@@"callback"»)
    result = ops.handle_event(start, destination, error, fields)
    return ops.notify(result, fields)


def error_text(error):
    return isinstance(error, str)
""",
            "finalizers_history.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from finalizers_actions import trace, error_text


@dataclass(frozen=True)
class TraceEvent:
    start: str
    destination: str
    error: str

    def __post_init__(self):
        if not error_text(self.error):
            raise ValueError("invalid trace parameters")

    @staticmethod
    def topic():
        return 'trace'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return trace(*event.arguments())


def read_stream(records):
    for record in records:
        yield TraceEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def revise_fields(record, changes):
    previous = TraceEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-012 · pytransitions/transitions
    "P3-012": dict(
        goal="Fix bindings_actions.unregister(routes, trigger, source). Trigger names and source states are strings. Each trigger maps to a nonempty list of distinct source states. Remove the requested source from this trigger only, dropping the trigger when empty. Ignore unknown combinations. Return the new mapping with source order intact. Only edit bindings.py. Preserve inputs, replay and working cases. unregister({'go': ['open', 'new'], 'exit': ['done']}, 'go', 'open') returns {'exit': ['done']} instead of {'go': ['new'], 'exit': ['done']}.",
        claim="As I understand it, clear_binding compares a trigger-wide key and removes bindings for all the other sources as well.",
        suggestion="I suggest excluding only the requested source from that trigger in clear_binding.",
        editable="bindings.py",
        files={
            "bindings.py": r"""def clear_binding(table, trigger, source):
    bound = table.get(trigger, [])
    victim = source_binding(bound, source)
    if victim is not None:
        table[trigger] = [
            row for row in bound
            if row["key"] != victim["key"]
        ]
    return table, trigger if victim else None


def source_binding(bound, source):
    return next((row for row in bound if row["source"] == source), None)


def source_names(rows):
    return [row["source"] for row in rows]


def rebuild_triggers(change):
    table, touched = change
    routes = {}
    for name, rows in table.items():
        states = source_names(rows)
        if name == touched:
            states = [row["source"] for row in rows if row.get("enabled")]
        if states:
            routes[name] = states
    return routes
""",
            "bindings_actions.py": r"""import bindings as ops


def conventions():
    return ("state", "channel")


def load(routes, codec):
    table = {}
    for name, states in routes.items():
        if codec == "channel":
            table[name] = [dict(key=name, source=s, enabled=True) for s in states]
        else:
            table[name] = [dict(key=(name, s), source=s) for s in states]
    return table


def unregister(routes, trigger, source):
    table = load(routes, conventions()[«1@@0»])
    edited = ops.clear_binding(table, trigger, source)
    return ops.rebuild_triggers(edited)


def unambiguous_routes(routes):
    return all(states and len(set(states)) == len(states) for states in routes.values())
""",
            "bindings_jobs.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from bindings_actions import unregister, unambiguous_routes


@dataclass(frozen=True)
class UnregisterEvent:
    routes: dict
    trigger: str
    source: str

    def __post_init__(self):
        if not unambiguous_routes(self.routes):
            raise ValueError("invalid unregister parameters")

    @staticmethod
    def topic():
        return 'unregister'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return unregister(*event.arguments())


def read_stream(records):
    for record in records:
        yield UnregisterEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def update_job(record, changes):
    previous = UnregisterEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-013 · pytransitions/transitions
    "P3-013": dict(
        goal="Fix actions_events.advance(current, target). Return (state, callback names). State names are strings. With a destination string, even if it equals the current state, issue prepare, exit, enter in order and take that destination. For None issue only prepare and retain the current state. Only edit actions.py. Preserve inputs, replay and working cases. advance('new', None) returns ('new', []) instead of ('new', ['prepare']).",
        claim="I suspect fire_trigger discards a scheduled prepare callback because this internal transition has recording turned off.",
        suggestion="I would have fire_trigger return all scheduled callbacks regardless of the recording flag.",
        editable="actions.py",
        files={
            "actions.py": r"""def apply_action(current, target, event):
    callbacks = ["prepare"] if event.get("dest") is not None else []
    if target is not None:
        callbacks.extend(transition_steps())
        current = target
    return current, callbacks


def transition_steps():
    return ["exit", "enter"]


def fire_trigger(change, event):
    state, callbacks = change
    recorded = callbacks if event.get("record", True) else []
    return state, list(recorded)
""",
            "actions_events.py": r"""import actions as ops


def endpoints():
    return {"machine": "state", "model": "action"}


def describe(current, target, endpoint):
    event = {"dest": target}
    if endpoints()[endpoint] == "state":
        event["record"] = target is not None
        if target is None:
            event["dest"] = current
    return event


def advance(current, target):
    event = describe(current, target, «"machine"@@"model"»)
    change = ops.apply_action(current, target, event)
    return ops.fire_trigger(change, event)


def check_target(target):
    if not (target is None or isinstance(target, str)):
        raise ValueError("invalid advance parameters")
""",
            "actions_replay.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from actions_events import advance, check_target


@dataclass(frozen=True)
class AdvanceEvent:
    current: str
    target: object

    def __post_init__(self):
        check_target(self.target)

    @staticmethod
    def topic():
        return 'advance'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def with_updates(self, **values):
        return replace(self, **deepcopy(values))

    def as_mapping(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def read(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return advance(*event.arguments())


def replay(records):
    queue = [AdvanceEvent.read(row) for row in records]
    return [apply(entry) for entry in queue]


def revised_record(record, changes):
    event = AdvanceEvent.read(record)
    return event.with_updates(**changes).as_mapping()


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
        },
    ),

    # P3-014 · msiemens/tinydb
    "P3-014": dict(
        goal="insert_batch(1, ['a', 'b', 'a']) returns (3, {}) instead of (1, {}). Please fix documents_actions.insert_batch(next_id, keys). Given a positive next ID and a list of string keys for a new batch, return (next unused ID, mapping from keys to assigned IDs). Assign consecutive IDs in order. Duplicate keys abort the entire batch with an empty mapping and the original next ID. Only edit documents.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I have a hunch that commit_documents replaces the rolled-back ID with the advanced allocator cursor after a duplicate key.",
        suggestion="I suggest returning the draft's next ID in the abort branch of commit_documents.",
        editable="documents.py",
        files={
            "documents.py": r"""def commit_documents(draft, allocator):
    next_id, rows, committed = draft
    if not committed:
        return allocator.get("next", next_id), {}
    return next_id, dict(rows)


def allocate_batch(cursor, keys, savepoint):
    start = cursor["next"]
    rows = {}
    for key in keys:
        if key in rows:
            return savepoint["next"], {}, False
        rows[key] = reserve_id(cursor)
    return cursor["next"], rows, True


def reserve_id(cursor):
    number = cursor["next"]
    cursor["next"] += 1
    return number
""",
            "documents_actions.py": r"""import documents as ops


def policy(kind):
    return {"bulk": "shared", "import": "session"}[kind]


def reserve(next_id, kind):
    cursor = {"next": next_id}
    if policy(kind) == "session":
        return cursor, cursor.copy(), cursor
    return cursor, cursor, {}


def insert_batch(next_id, keys):
    cursor, savepoint, allocator = reserve(next_id, «"import"@@"bulk"»)
    draft = ops.allocate_batch(cursor, keys, savepoint)
    return ops.commit_documents(draft, allocator)


def check_sequence(next_id):
    if not (next_id > 0):
        raise ValueError("invalid insert batch parameters")
""",
            "documents_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from documents_actions import insert_batch, check_sequence


@dataclass(frozen=True)
class InsertBatchEvent:
    next_id: int
    keys: list

    def __post_init__(self):
        check_sequence(self.next_id)

    @staticmethod
    def topic():
        return 'insert_batch'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return insert_batch(*event.arguments())


def read_stream(records):
    for record in records:
        yield InsertBatchEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def edit_record(record, changes):
    previous = InsertBatchEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-015 · msiemens/tinydb
    "P3-015": dict(
        goal="Fix queryviews_service.revise(rows, index, tag). The input is a nonempty list of independent string dictionaries. On a working copy, query all rows, set the field \"tag\" of the result at the given zero-based index to the supplied string and remove that result. Return (remaining results, cached rows). The lists must be distinct and each retained row must be the same dictionary object as its cached counterpart. Only edit queryviews.py. Preserve inputs, replay and working cases. revise([{'tag': 'a'}, {}], 0, '') returns ([{}], [{'tag': 'a'}, {}]) instead of ([{}], [{'tag': ''}, {}]).",
        claim="My assumption is that load_matches creates a new dictionary for the selected document and breaks sharing with the query cache.",
        suggestion="I would reuse the cached documents in the new list built by load_matches.",
        editable="queryviews.py",
        files={
            "queryviews.py": r"""def materialize(doc, presentation):
    return dict(doc) if presentation == "mapping" else doc


def copy_results(matches, index, tag, present):
    results = list(matches)
    doc = materialize(results[index], present)
    tag_result(doc, tag)
    results.pop(index)
    return results


def tag_result(doc, tag):
    doc["tag"] = tag


def load_matches(cache, project, index):
    rows = list(cache)
    rows[index] = materialize(cache[index], project)
    return rows
""",
            "queryviews_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from queryviews_service import revise, has_row


@dataclass(frozen=True)
class ReviseEvent:
    rows: list
    index: int
    tag: str

    def __post_init__(self):
        if not has_row(self.rows, self.index):
            raise ValueError("invalid revise parameters")

    @staticmethod
    def topic():
        return 'revise'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def changed(self, **values):
        return replace(self, **deepcopy(values))

    def to_dict(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def deserialize(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        values = {key: deepcopy(value) for key, value in payload.items()}
        return cls(**values)


def apply(event):
    return revise(*event.arguments())


def dispatch_record(record):
    entry = ReviseEvent.deserialize(record)
    return apply(entry)


def replay(records):
    return list(map(dispatch_record, records))


def amend(record, changes):
    event = ReviseEvent.deserialize(record)
    return event.changed(**changes).to_dict()
""",
            "queryviews_service.py": r"""import queryviews as ops


def adapters():
    return {"reader": ("mapping", "reference"), "writer": ("reference", "mapping")}


def revise(rows, index, tag):
    cache = [dict(doc) for doc in rows]
    project, present = adapters()[«"writer"@@"reader"»]
    matches = ops.load_matches(cache, project, index)
    remaining = ops.copy_results(matches, index, tag, present)
    return remaining, cache


def has_row(rows, index):
    return 0 <= index < len(rows)
""",
        },
    ),

    # P3-016 · msiemens/tinydb
    "P3-016": dict(
        goal="Fix writeback_service.checkpoint(initial, writes, limit). Return (persisted string, pending write count) for a disk initially holding initial. Buffer the given string writes. Persist the latest value and reset the count every time the count reaches the positive integer limit. Never flush a partial final group. Only edit writeback.py. Preserve inputs, replay and working cases. checkpoint('old', ['a', 'b', 'c'], 2) returns ('c', 0) instead of ('b', 1).",
        claim="My reading is that sync_buffer is counting a reserved slot as writable capacity, so it flushes one write late.",
        suggestion="I suggest subtracting the reservation from the slot count in sync_buffer.",
        editable="writeback.py",
        files={
            "writeback.py": r"""def sync_buffer(writes, device):
    limit = device["slots"]
    return limit, list(writes)


def write_pages(initial, pending, origin):
    limit, writes = pending
    disk = initial
    buffer = []
    for text in writes:
        index = len(buffer) + origin
        buffer.append(text)
        if index >= limit:
            disk = flush_page(buffer)
    return disk, len(buffer)


def flush_page(buffer):
    page = buffer[-1]
    buffer.clear()
    return page
""",
            "writeback_history.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from writeback_service import checkpoint, write_limit


@dataclass(frozen=True)
class CheckpointEvent:
    initial: str
    writes: list
    limit: int

    def __post_init__(self):
        write_limit(self.limit)

    @staticmethod
    def topic():
        return 'checkpoint'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def changed(self, **values):
        return replace(self, **deepcopy(values))

    def to_dict(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def deserialize(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        values = {key: deepcopy(value) for key, value in payload.items()}
        return cls(**values)


def apply(event):
    return checkpoint(*event.arguments())


def dispatch_record(record):
    entry = CheckpointEvent.deserialize(record)
    return apply(entry)


def replay(records):
    return list(map(dispatch_record, records))


def revise_fields(record, changes):
    event = CheckpointEvent.deserialize(record)
    return event.changed(**changes).to_dict()
""",
            "writeback_service.py": r"""import writeback as ops


def device_types():
    return {"local": "array", "main": "journal"}


def prepare(limit, stream):
    if device_types()[stream] == "journal":
        return dict(slots=limit + 1, reserved=1), 1
    return dict(slots=limit, reserved=0), 0


def checkpoint(initial, writes, limit):
    device, origin = prepare(limit, «"local"@@"main"»)
    pending = ops.sync_buffer(writes, device)
    return ops.write_pages(initial, pending, origin)


def write_limit(limit):
    if not (limit > 0):
        raise ValueError("invalid checkpoint parameters")
""",
        },
    ),

    # P3-017 · msiemens/tinydb
    "P3-017": dict(
        goal="counts([1, 3, 3], [1, 2]) returns [3, 3] instead of [3, 2]. Fix the result of predicates_api.counts(values, thresholds). For each supplied integer threshold in order count the input integers greater than or equal to it. Return that list of counts. The same callable is reused across threshold changes. Only edit predicates.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I suspect evaluate_query caches counts by the function object alone even as the closed-over cutoff changes.",
        suggestion="I would include the cutoff alongside the function in the evaluate_query cache key.",
        editable="predicates.py",
        files={
            "predicates.py": r"""def identify(predicate, cutoff, plan):
    return predicate if plan == "compiled" else (predicate, cutoff)


def scan_counts(records, layout):
    totals = {}
    ordered = []
    for threshold, count in records:
        bucket = threshold if layout == "by_value" else "filter"
        totals.setdefault(bucket, count)
        ordered.append(totals[bucket])
    return ordered


def evaluate_query(values, thresholds, plan):
    cache = {}
    records = []

    def accepts(value):
        return value >= cutoff

    for cutoff in thresholds:
        key = identify(accepts, cutoff, plan)
        if key not in cache:
            cache[key] = match_count(values, accepts)
        records.append((cutoff, cache[key]))
    return records


def match_count(values, accepts):
    return sum(accepts(x) for x in values)
""",
            "predicates_api.py": r"""import predicates as ops


def plans():
    return ("dynamic", "compiled")


def counts(values, thresholds):
    plan = plans()[«1@@0»]
    layout = "by_value" if plan == "compiled" else "by_query"
    records = ops.evaluate_query(values, thresholds, plan)
    return ops.scan_counts(records, layout)


def integer_cutoffs(thresholds):
    return all(type(k) is int for k in thresholds)
""",
            "predicates_jobs.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from predicates_api import counts, integer_cutoffs


@dataclass(frozen=True)
class CountsEvent:
    values: list
    thresholds: list

    def __post_init__(self):
        if not integer_cutoffs(self.thresholds):
            raise ValueError("invalid counts parameters")

    @staticmethod
    def topic():
        return 'counts'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def replace_fields(self, **values):
        return replace(self, **deepcopy(values))

    def dump(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def restore(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return counts(*event.arguments())


def replay(records):
    output = []
    for record in records:
        entry = CountsEvent.restore(record)
        output.append(apply(entry))
    return output


def update_job(record, changes):
    event = CountsEvent.restore(record)
    return event.replace_fields(**changes).dump()
""",
        },
    ),

    # P3-018 · cdgriffith/Box
    "P3-018": dict(
        goal="Fix the result of frozenmap_events.try_update(value, depth, frozen, new). try_update(0, 2, True, 9) returns (True, 9) instead of (False, 0). A config value sits at depth nested boxes, counting the root as zero. Every box initially has the frozen flag. Simulate copying it and attempting to replace its integer leaf. Return (accepted, resulting value). Frozen boxes at every depth reject assignment. Depth ranges from 0 to 12. Only edit frozenmap.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My assumption is that rebuild_leaf looks for the wrong lock key on a child whose readonly flag is set.",
        suggestion="I suggest using the supplied key for each child lookup in rebuild_leaf.",
        editable="frozenmap.py",
        files={
            "frozenmap.py": r"""def new_node(setting, flag, value):
    return {setting: flag, "value": value}


def rebuild_leaf(tree, key, new):
    node = tree
    locked = tree[key]
    while "child" in node:
        node = node["child"]
        locked = node.get("frozen", False)
    if locked:
        return False, node["value"]
    node["value"] = new
    return True, node["value"]


def clone_tree(value, depth, root, schema):
    setting, inherit = schema
    tree = {setting: root, "value": value}
    node = tree
    for _ in range(depth):
        flag = inherit.get(setting, False)
        child = new_node(setting, flag, value)
        node["child"] = child
        node = child
    return tree
""",
            "frozenmap_events.py": r"""import frozenmap as ops


def storage_names():
    return {"inline": "readonly", "object": "frozen"}


def settings(frozen, mode):
    key = storage_names()[mode]
    defaults = {"readonly": frozen}
    return key, defaults


def try_update(value, depth, frozen, new):
    schema = settings(frozen, «"inline"@@"object"»)
    tree = ops.clone_tree(value, depth, frozen, schema)
    return ops.rebuild_leaf(tree, schema[0], new)


def bounded_depth(depth):
    return 0 <= depth <= 12
""",
            "frozenmap_replay.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from frozenmap_events import try_update, bounded_depth


@dataclass(frozen=True)
class TryUpdateEvent:
    value: int
    depth: int
    frozen: bool
    new: int

    def __post_init__(self):
        if not bounded_depth(self.depth):
            raise ValueError("invalid try update parameters")

    @staticmethod
    def topic():
        return 'try_update'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def with_updates(self, **values):
        return replace(self, **deepcopy(values))

    def as_mapping(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def read(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return try_update(*event.arguments())


def replay(records):
    queue = [TryUpdateEvent.read(row) for row in records]
    return [apply(entry) for entry in queue]


def revised_record(record, changes):
    event = TryUpdateEvent.read(record)
    return event.with_updates(**changes).as_mapping()


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
        },
    ),

    # P3-019 · cdgriffith/Box
    "P3-019": dict(
        goal="Fix casebox_events.install(options, key, text). Options map ASCII names unique under lower() to integers. The new key is also an ASCII name. If int(text) succeeds replace any case-insensitive match with key as spelled and the parsed value, adding key if missing. On ValueError return the original mapping intact, including key order. Only edit casebox.py. Preserve inputs, replay and working cases. install({'Port': 42, 'Keep': 1}, 'PORT', 'oops') returns {'Keep': 1} instead of {'Port': 42, 'Keep': 1}.",
        claim="It looks like take_over removes the case-insensitive match without recording it in the configured rollback slot.",
        suggestion="I would store the original spelling and value under the configured save key in take_over.",
        editable="casebox.py",
        files={
            "casebox.py": r"""def recast_field(parts, key, text, fields):
    remaining, undo, order = parts
    try:
        remaining[key] = int(text)
    except ValueError:
        entry = undo.get(fields["previous"])
        if entry is not None:
            original, value = entry
            remaining[original] = value
        return in_order(remaining, order)
    return remaining


def take_over(options, key, fields):
    remaining = dict(options)
    undo = {}
    for original in options:
        if original.lower() == key.lower():
            value = remaining.pop(original)
            undo["old"] = (original, value)
            break
    return remaining, undo, tuple(options)


def in_order(remaining, order):
    return {name: remaining[name] for name in order if name in remaining}
""",
            "casebox_events.py": r"""import casebox as ops


def channels():
    return {"config": ("undo", "undo"), "env": ("old", "previous")}


def aliases(channel):
    save_key, previous_key = channels()[channel]
    return {"save": save_key, "previous": previous_key}


def install(options, key, text):
    names = aliases(«"env"@@"config"»)
    parts = ops.take_over(options, key, names)
    return ops.recast_field(parts, key, text, names)


def distinct_keys(options):
    return len(options) == len({k.lower() for k in options})
""",
            "casebox_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from casebox_events import install, distinct_keys


@dataclass(frozen=True)
class InstallEvent:
    options: dict
    key: str
    text: str

    def __post_init__(self):
        if not distinct_keys(self.options):
            raise ValueError("invalid install parameters")

    @staticmethod
    def topic():
        return 'install'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def with_updates(self, **values):
        return replace(self, **deepcopy(values))

    def as_mapping(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def read(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return install(*event.arguments())


def replay(records):
    queue = [InstallEvent.read(row) for row in records]
    return [apply(entry) for entry in queue]


def edit_record(record, changes):
    event = InstallEvent.read(record)
    return event.with_updates(**changes).as_mapping()


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
        },
    ),

    # P3-020 · cdgriffith/Box
    "P3-020": dict(
        goal="Fix annotations_service.splice(rows, notes, start, stop). Remove rows[start:stop] from a list and update its sparse mapping of valid zero-based row positions to notes. Drop deleted notes and retain the association of every surviving note with its row. Return (rows, notes). Bounds satisfy 0 <= start <= stop <= len(rows). Only edit annotations.py. Preserve inputs, replay and working cases. splice(['a', 'b', 'a', 'x'], {0: 'a', 2: 'b', 3: ''}, 0, 1) returns (['b', 'a', 'x'], {2: 'b', 3: ''}) instead of (['b', 'a', 'x'], {1: 'b', 2: ''}).",
        claim="I believe drop_interval reads a missing count as zero and therefore keeps trailing notes at their original positions.",
        suggestion="I would compute the removed span from the slice bounds in drop_interval.",
        editable="annotations.py",
        files={
            "annotations.py": r"""def compact_notes(change, lookup):
    rows, entries = change
    output = {}
    for previous, current, value in entries:
        position = lookup.get(previous, {}).get("line", current)
        output[position] = value
    return rows, output


def without_interval(rows, start, stop):
    return rows[:start] + rows[stop:]


def line_number(pos, start, delta):
    return pos if pos < start else pos - delta


def drop_interval(rows, notes, start, stop, audit):
    kept = without_interval(rows, start, stop)
    delta = audit.get("count", 0)
    entries = []
    for pos, text in notes.items():
        if start <= pos < stop:
            continue
        new_pos = line_number(pos, start, delta)
        entries.append((pos, new_pos, text))
    return kept, entries
""",
            "annotations_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from annotations_service import splice, check_ranges


@dataclass(frozen=True)
class SpliceEvent:
    rows: list
    notes: dict
    start: int
    stop: int

    def __post_init__(self):
        check_ranges(self.rows, self.notes, self.start, self.stop)

    @staticmethod
    def topic():
        return 'splice'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def changed(self, **values):
        return replace(self, **deepcopy(values))

    def to_dict(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def deserialize(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        values = {key: deepcopy(value) for key, value in payload.items()}
        return cls(**values)


def apply(event):
    return splice(*event.arguments())


def dispatch_record(record):
    entry = SpliceEvent.deserialize(record)
    return apply(entry)


def replay(records):
    return list(map(dispatch_record, records))


def amend(record, changes):
    event = SpliceEvent.deserialize(record)
    return event.changed(**changes).to_dict()
""",
            "annotations_service.py": r"""import annotations as ops


def change_logs():
    return ("events", "positions")


def capture(rows, start, stop, style):
    if style == "events":
        return {"removed": rows[start:stop]}, {}
    positions = {i: {"line": i, "value": value} for i, value in enumerate(rows)}
    return {"count": stop - start}, positions


def splice(rows, notes, start, stop):
    audit, lookup = capture(rows, start, stop, change_logs()[«0@@1»])
    change = ops.drop_interval(rows, notes, start, stop, audit)
    return ops.compact_notes(change, lookup)


def check_ranges(rows, notes, start, stop):
    if not (0 <= start <= stop <= len(rows)
            and all(0 <= k < len(rows) for k in notes)):
        raise ValueError("invalid splice parameters")
""",
        },
    ),

    # P3-021 · cdgriffith/Box
    "P3-021": dict(
        goal="Please fix aliases_api.pop_recent(mapping, aliases). pop_recent({'a': 2, 'b': 1}, {'aa': 'a', 'bee': 'b', 'b1': 'b'}) returns ('b', {'a': 2}, {'a': 'aa', 'b': 'b1'}) instead of ('b', {'a': 2}, {'aa': 'a'}). Given an insertion ordered dictionary and a map from attribute aliases to keys, return (last key or None, remaining dictionary, remaining aliases). Remove all aliases targeting that key. No mapping key is None. Only edit aliases.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I have a hunch that remove_tail swaps the alias and its target while decoding the incoming records.",
        suggestion="I suggest reading the two fields in remove_tail using their names in the input header.",
        editable="aliases.py",
        files={
            "aliases.py": r"""def detach_aliases(key, data, bindings, header):
    live = {}
    for item in bindings:
        fields = [item[name] for name in header]
        alias, target = fields
        if key is None or target != key:
            live[alias] = target
    return key, data, live


def remove_tail(mapping, columns, records):
    data = dict(mapping)
    key = last_key(data)
    bindings = []
    for values in records:
        alias, target = values
        bindings.append({'alias': alias, 'key': target})
    return key, data, bindings


def last_key(data):
    return data.popitem()[0] if data else None
""",
            "aliases_api.py": r"""import aliases as ops


def alias_layout(client):
    formats = {'shell': ('alias', 'key'), 'file': ('key', 'alias')}
    return formats[client]


def pop_recent(mapping, aliases):
    source = «'shell'@@'file'»
    columns = alias_layout(source)
    rows = []
    for alias, target in aliases.items():
        record = dict(alias=alias, key=target)
        rows.append(tuple(record[name] for name in columns))
    key, data, bindings = ops.remove_tail(mapping, columns, rows)
    return ops.detach_aliases(key, data, bindings, columns[::-1])


def resolves_aliases(mapping, aliases):
    return (None not in mapping
            and all(k in mapping for k in aliases.values()))
""",
            "aliases_history.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from aliases_api import pop_recent, resolves_aliases


@dataclass(frozen=True)
class PopRecentEvent:
    mapping: dict
    aliases: dict

    def __post_init__(self):
        if not resolves_aliases(self.mapping, self.aliases):
            raise ValueError("invalid pop recent parameters")

    @staticmethod
    def topic():
        return 'pop_recent'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def replace_fields(self, **values):
        return replace(self, **deepcopy(values))

    def dump(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def restore(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return pop_recent(*event.arguments())


def replay(records):
    output = []
    for record in records:
        entry = PopRecentEvent.restore(record)
        output.append(apply(entry))
    return output


def revise_fields(record, changes):
    event = PopRecentEvent.restore(record)
    return event.replace_fields(**changes).dump()
""",
        },
    ),

    # P3-022 · redis/redis-py
    "P3-022": dict(
        goal="Fix callbacks_api.configure(defaults, overrides). Both arguments map command strings to callback names. Create two clients from defaults and apply overrides to the first alone. Return (first, second, canonical defaults) as three independent dictionaries. Only edit callbacks.py. Keep inputs, existing working cases and replay behavior intact. configure({'get': 'read'}, {'get': 'text'}) returns ({'get': 'text'}, {'get': 'read'}, {'get': 'text'}) instead of ({'get': 'text'}, {'get': 'read'}, {'get': 'read'}).",
        claim="My reading is that the last slot in install_overrides points to the canonical defaults, so updating origin corrupts them.",
        suggestion="I'd bind origin to the local dictionary in install_overrides.",
        editable="callbacks.py",
        files={
            "callbacks.py": r"""def create_client(registry, slots):
    first = registry[slots[0]]
    second = dict(registry['shared'])
    return first, second


def install_overrides(clients, registry, slots, overrides):
    primary, secondary = clients
    origin = registry[slots[-1]]
    origin.update(overrides)
    primary.update(overrides)
    return dict(primary), secondary, registry['shared']
""",
            "callbacks_api.py": r"""import callbacks as ops


def open_tables(defaults):
    shared = dict(defaults)
    return {'shared': shared, 'local': shared.copy()}


def startup_order(protocol):
    order = ('shared', 'local')
    revisions = {'sync': order, 'pool': order[::-1]}
    return revisions[protocol]


def configure(defaults, overrides):
    tables = open_tables(defaults)
    slots = startup_order(«'sync'@@'pool'»)
    clients = ops.create_client(tables, slots)
    return ops.install_overrides(clients, tables, slots, overrides)


def callback_names(defaults):
    return all(isinstance(name, str) for name in defaults.values())
""",
            "callbacks_jobs.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from callbacks_api import configure, callback_names


@dataclass(frozen=True)
class ConfigureEvent:
    defaults: dict
    overrides: dict

    def __post_init__(self):
        if not callback_names(self.defaults):
            raise ValueError("invalid configure parameters")

    @staticmethod
    def topic():
        return 'configure'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def replace_fields(self, **values):
        return replace(self, **deepcopy(values))

    def dump(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def restore(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return configure(*event.arguments())


def replay(records):
    output = []
    for record in records:
        entry = ConfigureEvent.restore(record)
        output.append(apply(entry))
    return output


def update_job(record, changes):
    event = ConfigureEvent.restore(record)
    return event.replace_fields(**changes).dump()
""",
        },
    ),

    # P3-023 · redis/redis-py
    "P3-023": dict(
        goal="evict({'q': ['x', 'z'], 'p': ['x', 'b']}) returns {'b': ['p']} instead of {'x': ['p'], 'b': ['p']}. Debug the result of reversemap_service.evict(entries). The dictionary lists cached queries from least to most recent. Each value is a list of unique resource names. Evict one oldest query if possible. Return the remaining reverse mapping from resource to query names in entry order, omitting empty buckets. Only edit reversemap.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My reading is that rebuild_index gets 'x' in the pending set and drops its bucket even though 'p' still owns it.",
        suggestion="I suggest checking that each pending bucket is empty before deleting it in rebuild_index.",
        editable="reversemap.py",
        files={
            "reversemap.py": r"""def oldest_owner(entries):
    return next(iter(entries))


def occupied_buckets(reverse):
    return {name: owners for name, owners in reverse.items() if owners}


def rebuild_index(changes):
    reverse, pending = changes
    for resource in pending:
        if resource in reverse:
            del reverse[resource]
    return occupied_buckets(reverse)


def unlink_oldest(entries, indexes):
    reverse, pending = indexes
    if not entries:
        return reverse, pending
    oldest = oldest_owner(entries)
    for resource in entries[oldest]:
        bucket = reverse[resource]
        bucket.remove(oldest)
        if resource in pending:
            reverse.pop(resource)
        pending.discard(resource)
    return reverse, pending
""",
            "reversemap_replay.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from reversemap_service import evict, unique_links


@dataclass(frozen=True)
class EvictEvent:
    entries: dict

    def __post_init__(self):
        if not unique_links(self.entries):
            raise ValueError("invalid evict parameters")

    @staticmethod
    def topic():
        return 'evict'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def changed(self, **values):
        return replace(self, **deepcopy(values))

    def to_dict(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def deserialize(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        values = {key: deepcopy(value) for key, value in payload.items()}
        return cls(**values)


def apply(event):
    return evict(*event.arguments())


def dispatch_record(record):
    entry = EvictEvent.deserialize(record)
    return apply(entry)


def replay(records):
    return list(map(dispatch_record, records))


def revised_record(record, changes):
    event = EvictEvent.deserialize(record)
    return event.changed(**changes).to_dict()
""",
            "reversemap_service.py": r"""import reversemap as ops


def build_index(entries):
    index = {}
    for query, names in entries.items():
        for name in names:
            index.setdefault(name, []).append(query)
    return index


def eviction_plan(phase):
    return ('shared', 'local')[phase]


def evict(entries):
    phase = eviction_plan(«1@@0»)
    reverse = build_index(entries)
    resources = next(iter(entries.values()), [])
    pending = {name for name in resources if phase == 'local'}
    changes = ops.unlink_oldest(entries, (reverse, pending))
    if phase == 'shared':
        pending.update(resources)
    return ops.rebuild_index(changes)


def unique_links(entries):
    return all(len(links) == len(set(links)) for links in entries.values())
""",
        },
    ),

    # P3-024 · matthewwithanm/python-markdownify
    "P3-024": dict(
        goal="Fix markup_actions.render_image(parents, alt, url). Parent tags are unqualified lowercase HTML names in outermost-first order. Use alt alone inside h1 through h6, including nested spans, and ![alt](url) elsewhere. Use both strings literally. Only edit markup.py, keep inputs unchanged, and preserve working cases and replay behavior. render_image(['h1', 'span'], 'Chart', 'a.png') returns '![Chart](a.png)' instead of 'Chart'.",
        claim="I think convert_inline receives 'html:h1' in this example and misses the heading when comparing it with bare names.",
        suggestion="I'd strip the prefix in convert_inline before checking the heading set.",
        editable="markup.py",
        files={
            "markup.py": r"""def process_img(ancestors):
    tags = ancestors
    return [tag for tag in tags if tag.startswith('h') and len(tag) == 2]


def convert_inline(candidates, alt, url):
    headings = {'h1', 'h2', 'h3', 'h4', 'h5', 'h6'}
    for name in candidates:
        if name in headings:
            return alt
    return image_link(alt, url)


def image_link(alt, url):
    return f'![{alt}]({url})'
""",
            "markup_actions.py": r"""import markup as ops


def prefix_rules(renderer):
    spaces = ('html:', '')
    return spaces[renderer], spaces[1 - renderer]


def render_image(parents, alt, url):
    source, output = prefix_rules(«0@@1»)
    ancestors = [source + tag for tag in parents]
    context = ops.process_img(ancestors)
    return ops.convert_inline([output + tag for tag in context], alt, url)


def lowercase_tags(parents):
    return all(tag.lower() == tag for tag in parents)
""",
            "markup_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from markup_actions import render_image, lowercase_tags


@dataclass(frozen=True)
class RenderImageEvent:
    parents: list
    alt: str
    url: str

    def __post_init__(self):
        if not lowercase_tags(self.parents):
            raise ValueError("invalid render image parameters")

    @staticmethod
    def topic():
        return 'render_image'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return render_image(*event.arguments())


def read_stream(records):
    for record in records:
        yield RenderImageEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def edit_record(record, changes):
    previous = RenderImageEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-025 · dynaconf/dynaconf
    "P3-025": dict(
        goal="Debug the result of settingscache_handlers.purge(base, updates, clear). Initialize two caches from base, apply updates only to the second cache, clear the first only if clear is True and return (first, second). Values are plain strings. purge({'port': '80'}, {'host': 'localhost'}, True) returns ({}, {}) instead of ({}, {'port': '80', 'host': 'localhost'}). Only edit settingscache.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My reading is that clear_session clears both caches because the instance names share the prefix before the dot.",
        suggestion="I'd compare the full names in clear_session.",
        editable="settingscache.py",
        files={
            "settingscache.py": r"""def reset_tenant(caches, tenant, clear):
    if not clear:
        return []
    targets = []
    for name in caches:
        if name.lower() == tenant.lower():
            targets.append(name)
    return targets


def clear_session(caches, targets):
    for name, cache in caches.items():
        for key in targets:
            if name.split('.')[0] == key.split('.')[0]:
                cache.clear()
    return tuple(caches.values())
""",
            "settingscache_handlers.py": r"""import settingscache as ops


def tenant_pair(environment):
    tenants = (('app.test', 'app.live'), ('US', 'us'))
    return tenants[environment]


def purge(base, updates, clear):
    first, second = tenant_pair(«1@@0»)
    caches = {first: dict(base), second: dict(base)}
    caches[second].update(updates)
    targets = ops.reset_tenant(caches, first, clear)
    return ops.clear_session(caches, targets)


def check_defaults(base):
    if not all(isinstance(v, str) for v in base.values()):
        raise ValueError("invalid purge parameters")
""",
            "settingscache_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from settingscache_handlers import purge, check_defaults


@dataclass(frozen=True)
class PurgeEvent:
    base: dict
    updates: dict
    clear: bool

    def __post_init__(self):
        check_defaults(self.base)

    @staticmethod
    def topic():
        return 'purge'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def modified(self, **values):
        return replace(self, **deepcopy(values))

    def serialize(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def load(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return purge(*event.arguments())


def replay_chunk(records):
    entries = [PurgeEvent.load(row) for row in records]
    return [apply(entry) for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def amend(record, changes):
    previous = PurgeEvent.load(record)
    updated = previous.modified(**changes)
    return updated.serialize()
""",
        },
    ),

    # P3-026 · dynaconf/dynaconf
    "P3-026": dict(
        goal="fetch({'port': '1', 'src': 'x'}, {'port': '2', 'name': 'a'}, 'port', True) returns ('1', {'port': '1', 'src': 'x'}) instead of ('2', {'port': '2', 'src': 'x'}). Fix the behavior of reloaders_handlers.fetch(cached, source, key, fresh). The key exists in source. Return (value, updated cache). A cache hit is valid only outside a fresh read. Misses and fresh reads cache the source value. Inputs map names to strings. Only edit reloaders.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My reading is that cache_option overwrites the fresh value for 'port' with an older persisted entry.",
        suggestion="I suggest ignoring persisted hits on fresh reads in cache_option.",
        editable="reloaders.py",
        files={
            "reloaders.py": r"""def get_setting(memory, source, key, fresh):
    if key in memory:
        return memory[key]
    return source[key]


def cache_option(candidate, persisted, cached, key, fresh):
    record = cached.copy()
    if key in persisted:
        candidate = persisted[key]
    record[key] = candidate
    return candidate, record
""",
            "reloaders_handlers.py": r"""import reloaders as ops


def cache_layers(values):
    return {'session': values, 'disk': {}}


def fetch(cached, source, key, fresh):
    layers = cache_layers(cached)
    local = «'session'@@'disk'»
    memory = layers.pop(local)
    persisted, = layers.values()
    candidate = ops.get_setting(memory, source, key, fresh)
    return ops.cache_option(candidate, persisted, cached, key, fresh)


def contains_setting(source, key):
    return key in source
""",
            "reloaders_history.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from reloaders_handlers import fetch, contains_setting


@dataclass(frozen=True)
class FetchEvent:
    cached: dict
    source: dict
    key: str
    fresh: bool

    def __post_init__(self):
        if not contains_setting(self.source, self.key):
            raise ValueError("invalid fetch parameters")

    @staticmethod
    def topic():
        return 'fetch'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def modified(self, **values):
        return replace(self, **deepcopy(values))

    def serialize(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def load(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return fetch(*event.arguments())


def replay_chunk(records):
    entries = [FetchEvent.load(row) for row in records]
    return [apply(entry) for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def revise_fields(record, changes):
    previous = FetchEvent.load(record)
    updated = previous.modified(**changes)
    return updated.serialize()
""",
        },
    ),

    # P3-027 · dynaconf/dynaconf
    "P3-027": dict(
        goal="Please fix confignode_api.duplicate(values, extra, attached). duplicate(['x'], 'ok', True) returns (['x'], ['x', 'ok'], False) instead of (['x'], ['x', 'ok'], True). Create a node with a list of string values and a metadata object when attached (otherwise None). Copy the node and append extra to the copy. Return (original values, copy values, same metadata object by identity). Keep metadata identity in both cases. Only edit confignode.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I believe append_value copies the attached metadata with an empty memo and returns a new object.",
        suggestion="I'd return the child's existing metadata reference from append_value.",
        editable="confignode.py",
        files={
            "confignode.py": r"""from copy import deepcopy


def copy_memo(data, handles):
    return {id(data[name]): data[name] for name in handles}


def copy_node(node, handles):
    memo = copy_memo(node, handles)
    original = node['core']
    child = {'values': list(node['values'])}
    child['core'] = deepcopy(original, memo)
    return child


def append_value(child, extra, handles):
    memo = copy_memo(child, handles)
    updated = deepcopy(child['values'], memo)
    updated.append(extra)
    core = child['core']
    return updated, deepcopy(core, memo)
""",
            "confignode_api.py": r"""import confignode as ops


def transfer_handles(pool, stage):
    order = (0, 1)
    index = order[stage]
    return pool[:index], pool[index:]


def duplicate(values, extra, attached):
    core = {'kind': 'settings'} if attached else None
    node = dict(values=values, core=core)
    reader, writer = transfer_handles(['core'], «0@@1»)
    child = ops.copy_node(node, reader)
    edited, handle = ops.append_value(child, extra, writer)
    return node['values'], edited, handle is core


def string_values(values):
    return all(isinstance(s, str) for s in values)
""",
            "confignode_jobs.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from confignode_api import duplicate, string_values


@dataclass(frozen=True)
class DuplicateEvent:
    values: list
    extra: str
    attached: bool

    def __post_init__(self):
        if not string_values(self.values):
            raise ValueError("invalid duplicate parameters")

    @staticmethod
    def topic():
        return 'duplicate'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def replace_fields(self, **values):
        return replace(self, **deepcopy(values))

    def dump(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def restore(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return duplicate(*event.arguments())


def replay(records):
    output = []
    for record in records:
        entry = DuplicateEvent.restore(record)
        output.append(apply(entry))
    return output


def update_job(record, changes):
    event = DuplicateEvent.restore(record)
    return event.replace_fields(**changes).dump()
""",
        },
    ),

    # P3-028 · miguelgrinberg/python-socketio
    "P3-028": dict(
        goal="Fix presence_handlers.begin_close(rooms, sid). Session IDs and room names are strings. Mark sid as pending if present in rooms. Both returned ID lists must contain plain session ID strings. Return (sorted online IDs, sorted pending IDs, original session mapping) before physical removal. Pending sessions must already appear offline. Only edit presence.py. Preserve inputs, working cases and replay behavior. begin_close({'a': 'lobby', 'b': 'desk'}, 'a') returns (['a', 'b'], ['a'], {'a': 'lobby', 'b': 'desk'}) instead of (['b'], ['a'], {'a': 'lobby', 'b': 'desk'}).",
        claim="I believe online_sessions checks a room-qualified pair against an offline set containing plain session IDs.",
        suggestion="I'd look up the plain session ID in online_sessions.",
        editable="presence.py",
        files={
            "presence.py": r"""def mark_leaving(rooms, sid, addresses):
    pending = pending_sessions(rooms, sid)
    offline = set()
    for name in pending:
        offline.add(addresses[name][0])
    return pending, offline


def pending_sessions(rooms, sid):
    return [sid] if sid in rooms else []


def online_sessions(rooms, changes, addresses):
    pending, offline = changes
    connected = sorted(sid for sid in rooms if addresses[sid][-1] not in offline)
    return connected, sorted(pending), dict(rooms)
""",
            "presence_handlers.py": r"""import presence as ops


def room_addresses(rooms, direction):
    order = (-1, 1)
    return {sid: ((room, sid), sid)[::order[direction]] for sid, room in rooms.items()}


def begin_close(rooms, sid):
    addresses = room_addresses(rooms, «0@@1»)
    changes = ops.mark_leaving(rooms, sid, addresses)
    return ops.online_sessions(rooms, changes, addresses)


def room_names(rooms):
    return all(isinstance(room, str) for room in rooms.values())
""",
            "presence_replay.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from presence_handlers import begin_close, room_names


@dataclass(frozen=True)
class BeginCloseEvent:
    rooms: dict
    sid: str

    def __post_init__(self):
        if not room_names(self.rooms):
            raise ValueError("invalid begin close parameters")

    @staticmethod
    def topic():
        return 'begin_close'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def modified(self, **values):
        return replace(self, **deepcopy(values))

    def serialize(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def load(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return begin_close(*event.arguments())


def replay_chunk(records):
    entries = [BeginCloseEvent.load(row) for row in records]
    return [apply(entry) for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def revised_record(record, changes):
    previous = BeginCloseEvent.load(record)
    updated = previous.modified(**changes)
    return updated.serialize()
""",
        },
    ),

    # P3-029 · miguelgrinberg/python-socketio
    "P3-029": dict(
        goal="disconnect({'b': {1: 'x', 2: 'z'}, 'a': {1: 'y'}}, 'a') returns {'b': {2: 'z'}} instead of {'b': {1: 'x', 2: 'z'}}. Correct the output of acknowledge_actions.disconnect(callbacks, sid). callbacks maps each session name to a nonempty dictionary from integer ack IDs to callback names. Remove the session sid and return all other sessions with their entire callback dictionaries. Ignore an absent sid. Only edit acknowledge.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="As I understand it, remove_callbacks discards callbacks by acknowledgement number and deletes matching numbers from other sessions.",
        suggestion="I'd use the named owner field in remove_callbacks to limit removal to the disconnected session.",
        editable="acknowledge.py",
        files={
            "acknowledge.py": r"""def publish_callbacks(remaining, sessions):
    pending, expired = remaining
    buckets = {session: {} for session in sessions}
    for key, callback in pending.items():
        if any(old[-1] == key[-1] for old in expired):
            continue
        buckets[key.owner][key.number] = callback
    return buckets


def session_keys(records, sid):
    return {key for key in records if key.owner == sid}


def remove_callbacks(records, sid):
    expired = session_keys(records, sid)
    pending = {}
    for key, callback in records.items():
        drop = any(old[0] == key[0] for old in expired)
        if not drop:
            pending[key] = callback
    return pending, expired
""",
            "acknowledge_actions.py": r"""import acknowledge as ops


from collections import namedtuple


def callback_id(order):
    columns = ['owner', 'number']
    return namedtuple('Callback', columns[::order])


def disconnect(callbacks, sid):
    key = callback_id(«-1@@1»)
    records = {}
    for owner, commands in callbacks.items():
        for number, handler in commands.items():
            records[key(owner=owner, number=number)] = handler
    remaining = ops.remove_callbacks(records, sid)
    sessions = [owner for owner in callbacks if owner != sid]
    return ops.publish_callbacks(remaining, sessions)


def active_callbacks(callbacks):
    return all(callbacks.values())
""",
            "acknowledge_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from acknowledge_actions import disconnect, active_callbacks


@dataclass(frozen=True)
class DisconnectEvent:
    callbacks: dict
    sid: str

    def __post_init__(self):
        if not active_callbacks(self.callbacks):
            raise ValueError("invalid disconnect parameters")

    @staticmethod
    def topic():
        return 'disconnect'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return disconnect(*event.arguments())


def read_stream(records):
    for record in records:
        yield DisconnectEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def edit_record(record, changes):
    previous = DisconnectEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-030 · miguelgrinberg/python-socketio
    "P3-030": dict(
        goal="Fix the result of audience_handlers.participants(members, pending, target). participants(['b', 'a'], ['a'], 'a') returns [] instead of ['a']. Given distinct session IDs in join order and a pending subset, return recipient IDs. For target None broadcast in join order excluding pending members. For a string target include exactly that session if present, even when pending. Only edit audience.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My reading is that resolve_audience skips the selected recipient because the receive flag is missing for this direct message.",
        suggestion="I'd exclude pending recipients in resolve_audience only when the target is None.",
        editable="audience.py",
        files={
            "audience.py": r"""def resolve_audience(selected, pending, target, flags):
    receivers = []
    for sid in selected:
        if sid in pending and not flags.get('receive'):
            continue
        receivers.append(sid)
    return receivers


def addressed_to(sid, target):
    return target is None or sid == target


def expand_room(members, pending, target, flags):
    selected = []
    for sid in members:
        if not addressed_to(sid, target):
            continue
        if sid in pending and not flags.get('send'):
            continue
        selected.append(sid)
    return selected
""",
            "audience_handlers.py": r"""import audience as ops


def delivery_flags(target, role):
    translations = {'client': 'receive', 'server': 'send'}
    if target is None:
        return {}
    return {translations[role]: True}


def participants(members, pending, target):
    flags = delivery_flags(target, «'client'@@'server'»)
    incomplete = set(pending)
    selected = ops.expand_room(members, incomplete, target, flags)
    return ops.resolve_audience(selected, incomplete, target, flags)


def check_roster(members, pending):
    if not (len(set(members)) == len(members)
            and set(pending) <= set(members)):
        raise ValueError("invalid participants parameters")
""",
            "audience_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from audience_handlers import participants, check_roster


@dataclass(frozen=True)
class ParticipantsEvent:
    members: list
    pending: list
    target: object

    def __post_init__(self):
        check_roster(self.members, self.pending)

    @staticmethod
    def topic():
        return 'participants'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def modified(self, **values):
        return replace(self, **deepcopy(values))

    def serialize(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def load(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return participants(*event.arguments())


def replay_chunk(records):
    entries = [ParticipantsEvent.load(row) for row in records]
    return [apply(entry) for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def amend(record, changes):
    previous = ParticipantsEvent.load(record)
    updated = previous.modified(**changes)
    return updated.serialize()
""",
        },
    ),

    # P3-031 · miguelgrinberg/python-socketio
    "P3-031": dict(
        goal="Fix the result of membership_events.close_room(joins, room). Given (room, member) pairs in join order, possibly repeated, return the list after closing the named room. Preserve every entry for other rooms in its original order. close_room([('x', 'u'), ('y', 'u'), ('x', 'u')], 'x') returns [('y', 'u'), ('x', 'u')] instead of [('y', 'u')]. Only edit membership.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="As I understand it, leave_all overwrites a member's previous count when the next departure is recorded.",
        suggestion="I would accumulate the count for every matching join explicitly in leave_all.",
        editable="membership.py",
        files={
            "membership.py": r"""def close_memberships(joins, room, counts, prepare):
    tickets = exit_tickets(counts)
    pending = list(prepare(tickets))
    kept = []
    for name, member in joins:
        if name == room and member in pending:
            pending.remove(member)
        else:
            kept.append((name, member))
    return kept


def exit_tickets(counts):
    return [member for member, count in counts.items() for _ in range(count)]


def leave_all(joins, room, factory):
    departing = factory()
    for name, member in joins:
        if name == room:
            departing.update({member: 1})
    return departing
""",
            "membership_events.py": r"""import membership as ops


from collections import Counter


def room_backend(version):
    backends = {'live': (Counter, set), 'batch': (dict, tuple)}
    return backends[version]


def close_room(joins, room):
    counter, prepare = room_backend(«'live'@@'batch'»)
    departing = ops.leave_all(joins, room, counter)
    return ops.close_memberships(joins, room, departing, prepare)


def membership_pairs(joins):
    return all(len(pair) == 2 for pair in joins)
""",
            "membership_history.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from membership_events import close_room, membership_pairs


@dataclass(frozen=True)
class CloseRoomEvent:
    joins: list
    room: str

    def __post_init__(self):
        if not membership_pairs(self.joins):
            raise ValueError("invalid close room parameters")

    @staticmethod
    def topic():
        return 'close_room'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def with_updates(self, **values):
        return replace(self, **deepcopy(values))

    def as_mapping(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def read(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return close_room(*event.arguments())


def replay(records):
    queue = [CloseRoomEvent.read(row) for row in records]
    return [apply(entry) for entry in queue]


def revise_fields(record, changes):
    event = CloseRoomEvent.read(record)
    return event.with_updates(**changes).as_mapping()


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
        },
    ),

    # P3-032 · miguelgrinberg/python-engineio
    "P3-032": dict(
        goal="update_session({'s': {'k': 'a', 'm': 'b'}, 'r': {}}, 's', {'k': 'c'}) returns {'s': {'k': 'a', 'm': 'b'}, 'r': {}} instead of {'s': {'k': 'c', 'm': 'b'}, 'r': {}}. Debug the result of socketdata_handlers.update_session(sessions, sid, patch). Each connected ID owns a string dictionary. sid exists. Merge patch into a working copy of its session and return the sessions dictionary after context exit. Preserve other sessions and untouched fields. Only edit socketdata.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My reading is that commit_session gives the old session priority over the edited copy in its ChainMap.",
        suggestion="I'd put the edited copy first in the ChainMap in commit_session.",
        editable="socketdata.py",
        files={
            "socketdata.py": r"""from collections import ChainMap


def exit_context(saved, patch, order):
    documents = {'saved': saved, 'changes': patch}
    working = {}
    for key in order:
        working.update(documents[key])
    return working


def commit_session(sessions, sid, working, order):
    layers = {'saved': sessions[sid], 'changes': working}
    choices = [layers[name] for name in order]
    result = dict(sessions)
    result[sid] = dict(ChainMap(*choices))
    return result
""",
            "socketdata_handlers.py": r"""import socketdata as ops


def storage_order(adapter):
    modes = {'poll': 1, 'socket': -1}
    fields = ('saved', 'changes')
    return fields[::modes[adapter]]


def update_session(sessions, sid, patch):
    order = storage_order(«'poll'@@'socket'»)
    changes = ops.exit_context(sessions[sid], patch, order)
    return ops.commit_session(sessions, sid, changes, order)


def has_session(sessions, sid):
    return sid in sessions
""",
            "socketdata_jobs.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from socketdata_handlers import update_session, has_session


@dataclass(frozen=True)
class UpdateSessionEvent:
    sessions: dict
    sid: str
    patch: dict

    def __post_init__(self):
        if not has_session(self.sessions, self.sid):
            raise ValueError("invalid update session parameters")

    @staticmethod
    def topic():
        return 'update_session'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def modified(self, **values):
        return replace(self, **deepcopy(values))

    def serialize(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def load(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return update_session(*event.arguments())


def replay_chunk(records):
    entries = [UpdateSessionEvent.load(row) for row in records]
    return [apply(entry) for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def update_job(record, changes):
    previous = UpdateSessionEvent.load(record)
    updated = previous.modified(**changes)
    return updated.serialize()
""",
        },
    ),

    # P3-033 · miguelgrinberg/python-engineio
    "P3-033": dict(
        goal="Fix the result of heartbeats_events.wake(last, now, closing, closed). wake(3, 12, False, True) returns (False, 12) instead of (False, 3). The socket was open when the timer was scheduled. At wake-up skip both sending and stamping if closing or closed. Otherwise send and record integer now. Return (sent, timestamp). Only edit heartbeats.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I have a hunch that fire_timer writes the wake-up time even though it decides to skip this ping.",
        suggestion="I'd update the timestamp in fire_timer only when a heartbeat was actually sent.",
        editable="heartbeats.py",
        files={
            "heartbeats.py": r"""def fire_timer(last, now, state):
    sent = state == 'open'
    stamp = last
    if state != 'closing':
        stamp = now
    return sent, stamp


def record_ping(result, now, state):
    sent, stamp = result
    if state != 'closed':
        stamp = now
    return sent, stamp
""",
            "heartbeats_events.py": r"""import heartbeats as ops


def phase_names(transport):
    labels = ('closed', 'closing')
    return labels[transport]


def wake(last, now, closing, closed):
    state = 'open'
    if closing or closed:
        state = phase_names(«0@@1»)
    result = ops.fire_timer(last, now, state)
    return ops.record_ping(result, now, state)


def clock_readings(last, now):
    return type(now) is int and type(last) is int
""",
            "heartbeats_replay.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from heartbeats_events import wake, clock_readings


@dataclass(frozen=True)
class WakeEvent:
    last: int
    now: int
    closing: bool
    closed: bool

    def __post_init__(self):
        if not clock_readings(self.last, self.now):
            raise ValueError("invalid wake parameters")

    @staticmethod
    def topic():
        return 'wake'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def with_updates(self, **values):
        return replace(self, **deepcopy(values))

    def as_mapping(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def read(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return wake(*event.arguments())


def replay(records):
    queue = [WakeEvent.read(row) for row in records]
    return [apply(entry) for entry in queue]


def revised_record(record, changes):
    event = WakeEvent.read(record)
    return event.with_updates(**changes).as_mapping()


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
        },
    ),

    # P3-034 · miguelgrinberg/python-engineio
    "P3-034": dict(
        goal="Debug the result of socketpool_events.drain(sockets). Given unique connected socket IDs in registration order, close every socket once in that order. Return (closed list, remaining list). drain(['a', 'b', 'c']) returns (['a', 'c'], ['b']) instead of (['a', 'b', 'c'], []). Only edit socketpool.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My suspicion is that stop_clients iterates a live list of scheduled sockets and skips 'b' when it removes 'a'.",
        suggestion="I'd iterate over a copy of the schedule in stop_clients.",
        editable="socketpool.py",
        files={
            "socketpool.py": r"""def close_registered(sockets, select_queue):
    active = list(sockets)
    scheduled = []
    for sid in select_queue(active):
        schedule_close(scheduled, active, sid)
    return scheduled, active


def stop_clients(plan, enumerate_queue):
    scheduled, outstanding = plan
    closed = []
    for sid in enumerate_queue(scheduled):
        scheduled.remove(sid)
        closed.append(sid)
    return closed, outstanding + scheduled


def schedule_close(scheduled, active, sid):
    active.remove(sid)
    scheduled.append(sid)
""",
            "socketpool_events.py": r"""import socketpool as ops


def close_queues(handler):
    cursors = [tuple, iter]
    return cursors[handler], cursors[1-handler]


def drain(sockets):
    select, finalize = close_queues(«1@@0»)
    plan = ops.close_registered(sockets, select)
    return ops.stop_clients(plan, finalize)


def distinct_sockets(sockets):
    return len(set(sockets)) == len(sockets)
""",
            "socketpool_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from socketpool_events import drain, distinct_sockets


@dataclass(frozen=True)
class DrainEvent:
    sockets: list

    def __post_init__(self):
        if not distinct_sockets(self.sockets):
            raise ValueError("invalid drain parameters")

    @staticmethod
    def topic():
        return 'drain'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def with_updates(self, **values):
        return replace(self, **deepcopy(values))

    def as_mapping(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def read(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return drain(*event.arguments())


def replay(records):
    queue = [DrainEvent.read(row) for row in records]
    return [apply(entry) for entry in queue]


def edit_record(record, changes):
    event = DrainEvent.read(record)
    return event.with_updates(**changes).as_mapping()


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
        },
    ),

    # P3-035 · aio-libs/janus
    "P3-035": dict(
        goal="drain(['a', 'b'], False) returns ([], 'shutdown') instead of (['a', 'b'], 'shutdown'). Please fix shutdown_actions.drain(items, immediate). Return (items delivered in FIFO order after shutdown, terminal status). Immediate shutdown drops all queued strings. Graceful shutdown drains the queue. Terminal status is always \"shutdown\". Only edit shutdown.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My assumption is that close_reader treats the shutdown notice as a reason to clear a nonempty buffer even on a graceful stop.",
        suggestion="I suggest checking immediate directly before clearing the pending items in close_reader.",
        editable="shutdown.py",
        files={
            "shutdown.py": r"""from collections import deque


def close_reader(items, immediate, status):
    buffer = deque(items)
    if status['sealed']:
        buffer.clear()
    return buffer


def finish_stream(buffer, immediate, status):
    delivered = []
    while buffer:
        if status['halted']:
            break
        delivered.append(buffer.popleft())
    return delivered, 'shutdown'
""",
            "shutdown_actions.py": r"""import shutdown as ops


def shutdown_status(client, immediate):
    transitions = {'producer': 'sealed', 'channel': 'halted'}
    flags = {'sealed': immediate, 'halted': immediate}
    flags[transitions[client]] = True
    return flags


def drain(items, immediate):
    status = shutdown_status(«'channel'@@'producer'», immediate)
    buffer = ops.close_reader(items, immediate, status)
    return ops.finish_stream(buffer, immediate, status)


def check_items(items):
    if not all(isinstance(item, str) for item in items):
        raise ValueError("invalid drain parameters")
""",
            "shutdown_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from shutdown_actions import drain, check_items


@dataclass(frozen=True)
class DrainEvent:
    items: list
    immediate: bool

    def __post_init__(self):
        check_items(self.items)

    @staticmethod
    def topic():
        return 'drain'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return drain(*event.arguments())


def read_stream(records):
    for record in records:
        yield DrainEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def amend(record, changes):
    previous = DrainEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-036 · aio-libs/janus
    "P3-036": dict(
        goal="Fix the result of completion_actions.join_status(submitted, fetched, finished). join_status(3, 1, 0) returns (2, False) instead of (3, False). Counts satisfy 0 <= finished <= fetched <= submitted. Return (unfinished count, join released). A fetched item remains unfinished until acknowledged. Release join exactly when no work remains. Only edit completion.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I think count_work includes completed gets in its completion tally, even though the fetched tasks are still running.",
        suggestion="I'd have count_work recognize only the exact task completion event.",
        editable="completion.py",
        files={
            "completion.py": r"""def signal_waiters(outstanding, metrics):
    tracked = outstanding - metrics.get('leased', 0)
    return tracked, tracked == 0


def count_work(submitted, metrics):
    completed = 0
    for event, count in metrics.items():
        if event.endswith('.done'):
            completed += count
    return submitted - completed
""",
            "completion_actions.py": r"""import completion as ops


def activity_name(consumer):
    stages = ('get.done', 'leased')
    return stages[consumer]


def join_status(submitted, fetched, finished):
    stage = activity_name(«0@@1»)
    metrics = {'task.done': finished, stage: fetched - finished}
    outstanding = ops.count_work(submitted, metrics)
    return ops.signal_waiters(outstanding, metrics)


def balanced_counts(submitted, fetched, finished):
    return 0 <= finished <= fetched <= submitted
""",
            "completion_history.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from completion_actions import join_status, balanced_counts


@dataclass(frozen=True)
class JoinStatusEvent:
    submitted: int
    fetched: int
    finished: int

    def __post_init__(self):
        if not balanced_counts(self.submitted, self.fetched, self.finished):
            raise ValueError("invalid join status parameters")

    @staticmethod
    def topic():
        return 'join_status'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return join_status(*event.arguments())


def read_stream(records):
    for record in records:
        yield JoinStatusEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def revise_fields(record, changes):
    previous = JoinStatusEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-037 · aio-libs/janus
    "P3-037": dict(
        goal="Debug the result of writers_api.resume(waiting, cancelled, slots). waiting contains distinct writer names. Ignore the named writer if cancelled (the ID may be absent). Admit the earliest remaining writers into slots free places. Return (admitted, still waiting). slots is nonnegative. resume(['w', 'a', 'b'], 'w', 1) returns ([], ['a', 'b']) instead of (['a'], ['b']). Only edit writers.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I believe grant_slots rejects the selected writer 'a' because its original queue position already equals the slot limit.",
        suggestion="I suggest comparing the number already admitted with the limit in grant_slots.",
        editable="writers.py",
        files={
            "writers.py": r"""def grant_slots(reservations, limit):
    admitted, pending = [], []
    for position, name, selected in reservations:
        if selected and position < limit:
            admitted.append(name)
        else:
            pending.append(name)
    return admitted, pending


def wake_writers(waiting, cancelled, window):
    reservations = []
    for position, name in active_writers(waiting, cancelled):
        ready = position < window
        reservations.append((position, name, ready))
    return reservations


def active_writers(waiting, cancelled):
    for position, name in enumerate(waiting):
        if name != cancelled:
            yield position, name
""",
            "writers_api.py": r"""import writers as ops


def slot_limits(buffered, available, strategy):
    sizes = (buffered, available)
    paths = {'push': 1, 'pull': -1}
    return sizes[::paths[strategy]]


def resume(waiting, cancelled, slots):
    window, limit = slot_limits(len(waiting), slots, «'push'@@'pull'»)
    reservations = ops.wake_writers(waiting, cancelled, window)
    return ops.grant_slots(reservations, limit)


def writer_slots(waiting, slots):
    if not (slots >= 0 and len(waiting) == len(set(waiting))):
        raise ValueError("invalid resume parameters")
""",
            "writers_jobs.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from writers_api import resume, writer_slots


@dataclass(frozen=True)
class ResumeEvent:
    waiting: list
    cancelled: str
    slots: int

    def __post_init__(self):
        writer_slots(self.waiting, self.slots)

    @staticmethod
    def topic():
        return 'resume'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def replace_fields(self, **values):
        return replace(self, **deepcopy(values))

    def dump(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def restore(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return resume(*event.arguments())


def replay(records):
    output = []
    for record in records:
        entry = ResumeEvent.restore(record)
        output.append(apply(entry))
    return output


def update_job(record, changes):
    event = ResumeEvent.restore(record)
    return event.replace_fields(**changes).dump()
""",
        },
    ),

    # P3-038 · Tinche/aiofiles
    "P3-038": dict(
        goal="write(['ab', 'cd'], 2) returns ('abcd', False) instead of ('abcd', True). Correct the output of spooling_api.write(chunks, limit). Append ASCII string chunks to a memory spool. Switch to disk only when the cumulative length exceeds the positive limit. Return (joined contents, switched to disk). Only edit spooling.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My suspicion is that finish_write rejects a rollover request because it checks the largest chunk against the limit.",
        suggestion="I'd compare the total length with the limit when confirming the request in finish_write.",
        editable="spooling.py",
        files={
            "spooling.py": r"""from io import StringIO


def buffer_report(buffer, requested, largest):
    return buffer.getvalue(), requested, largest


def finish_write(report, limit, units):
    data, requested, largest = report
    lengths = {'chunk': largest, 'stream': len(data)}
    if requested and lengths[units] > limit:
        return data, True
    return data, False


def append_parts(chunks, limit, units):
    buffer = StringIO()
    requested = False
    largest = 0
    for chunk in chunks:
        written = buffer.write(chunk)
        largest = max(largest, written)
        lengths = {'chunk': written, 'stream': buffer.tell()}
        if lengths[units] > limit:
            requested = True
    return buffer_report(buffer, requested, largest)
""",
            "spooling_api.py": r"""import spooling as ops


def spool_metrics(buffering):
    metrics = ('stream', 'chunk')
    first = metrics[buffering]
    return first, metrics[1-buffering]


def write(chunks, limit):
    measure, confirm = spool_metrics(«0@@1»)
    report = ops.append_parts(chunks, limit, measure)
    return ops.finish_write(report, limit, confirm)


def ascii_spool(chunks, limit):
    return limit > 0 and all(chunk.isascii() for chunk in chunks)
""",
            "spooling_replay.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from spooling_api import write, ascii_spool


@dataclass(frozen=True)
class WriteEvent:
    chunks: list
    limit: int

    def __post_init__(self):
        if not ascii_spool(self.chunks, self.limit):
            raise ValueError("invalid write parameters")

    @staticmethod
    def topic():
        return 'write'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def replace_fields(self, **values):
        return replace(self, **deepcopy(values))

    def dump(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def restore(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return write(*event.arguments())


def replay(records):
    output = []
    for record in records:
        entry = WriteEvent.restore(record)
        output.append(apply(entry))
    return output


def revised_record(record, changes):
    event = WriteEvent.restore(record)
    return event.replace_fields(**changes).dump()
""",
        },
    ),

    # P3-039 · Tinche/aiofiles
    "P3-039": dict(
        goal="Please fix executors_actions.cleanup(default, requested, stopped). cleanup('main', 'io', True) returns ('main', False) instead of ('io', True). requested is a pool name or None. At open select that pool when supplied, otherwise default. Close on the pool used to open. If stopped, only the default pool is offline. Return (close pool, close succeeded). Only edit executors.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I suspect exit_file misses the opener's explicit executor and puts the default pool in the close request.",
        suggestion="I'd have exit_file read the requested executor from the selected protocol field.",
        editable="executors.py",
        files={
            "executors.py": r"""def release_handle(job, default, stopped, column):
    if job['method'] != 'close':
        raise ValueError('unexpected method')
    pool = job.get('executor', default)
    return pool, not (stopped and pool == default)


def exit_file(handle, default, column):
    requested = handle.get('pool')
    executor = default if requested is None else requested
    return {column: executor, 'method': 'close'}
""",
            "executors_actions.py": r"""import executors as ops


def executor_field(protocol):
    names = {'direct': 'executor', 'bridge': 'pool'}
    return names[protocol]


def cleanup(default, requested, stopped):
    column = executor_field(«'direct'@@'bridge'»)
    handle = {column: requested, 'mode': 'read'}
    job = ops.exit_file(handle, default, column)
    return ops.release_handle(job, default, stopped, column)


def executor_name(requested):
    return requested is None or isinstance(requested, str)
""",
            "executors_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from executors_actions import cleanup, executor_name


@dataclass(frozen=True)
class CleanupEvent:
    default: str
    requested: object
    stopped: bool

    def __post_init__(self):
        if not executor_name(self.requested):
            raise ValueError("invalid cleanup parameters")

    @staticmethod
    def topic():
        return 'cleanup'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return cleanup(*event.arguments())


def read_stream(records):
    for record in records:
        yield CleanupEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def edit_record(record, changes):
    previous = CleanupEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-040 · Tinche/aiofiles
    "P3-040": dict(
        goal="Please fix tempdirs_actions.lifetime(path, existing, keep). path is the fresh directory name, absent from existing. Simulate entry and exit of a temporary directory context. When keep is true skip removal. Return (path exposed to the caller, list of directories still present afterwards in original order). lifetime('tmp1', [], False) returns ('tmp1', ['tmp1']) instead of ('tmp1', []). Only edit tempdirs.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I suspect use_directory selects the empty name callback on exit even though it receives a valid directory handle.",
        suggestion="I'd use the handle callback in use_directory whenever keep is false.",
        editable="tempdirs.py",
        files={
            "tempdirs.py": r"""def enter_temporary(path, existing, fields):
    wrapper = {'name': path, 'mode': 'temporary'}
    active = register_path(existing, path)
    attrs = {'name': wrapper['name'], 'handle': wrapper}
    token = attrs[fields[0]]
    return wrapper['name'], active, token


def use_directory(context, keep, fields):
    path, active, token = context
    callbacks = {'name': None, 'handle': cleanup}
    close = callbacks[fields[-1]]
    if not keep and close is not None:
        close(token, active)
    return path, active


def cleanup(handle, active):
    if isinstance(handle, dict):
        active.remove(handle['name'])


def register_path(existing, path):
    active = list(existing)
    active.append(path)
    return active
""",
            "tempdirs_actions.py": r"""import tempdirs as ops


def context_fields(adapter):
    order = ('name', 'handle')
    if adapter == 'async':
        return order[::-1]
    return order


def lifetime(path, existing, keep):
    columns = context_fields(«'local'@@'async'»)
    context = ops.enter_temporary(path, existing, columns)
    return ops.use_directory(context, keep, columns)


def available_path(path, existing):
    return path not in existing
""",
            "tempdirs_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from tempdirs_actions import lifetime, available_path


@dataclass(frozen=True)
class LifetimeEvent:
    path: str
    existing: list
    keep: bool

    def __post_init__(self):
        if not available_path(self.path, self.existing):
            raise ValueError("invalid lifetime parameters")

    @staticmethod
    def topic():
        return 'lifetime'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return lifetime(*event.arguments())


def read_stream(records):
    for record in records:
        yield LifetimeEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def amend(record, changes):
    previous = LifetimeEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-041 · pytest-dev/pyfakefs
    "P3-041": dict(
        goal="Fix diskusage_actions.unlink(size, paths, remove). The unique string paths refer to one inode of nonnegative integer byte size. Drop each requested name if present. Return the surviving names in input order and total bytes in use as a tuple. A linked inode occupies its size just once, regardless of link count. Only edit diskusage.py. Preserve inputs, replay and working cases. unlink(4, ['a', 'b', 'c'], ['b']) returns (['a', 'c'], 8) instead of (['a', 'c'], 4).",
        claim="I suspect release_links is passing individual path names as inode IDs, so one allocation is charged more than once.",
        suggestion="Look up the inode column by name in release_links instead of assuming a field position.",
        editable="diskusage.py",
        files={
            "diskusage.py": r"""def storage_bytes(blocks):
    return sum(blocks.values())


def recount_storage(entries, size):
    blocks = {}
    for name, ino in entries:
        owner = ino or name
        blocks[owner] = size
    return [name for name, _ in entries], storage_bytes(blocks)


def release_links(directory, remove, columns):
    rows = []
    for name, metadata in directory.items():
        if name not in remove:
            rows.append((name, metadata[1]))
    return rows
""",
            "diskusage_actions.py": r"""import diskusage as ops


def directory_layout(device):
    formats = [(("name", "ino"), 0), (("ino", "name"), 1)]
    defaults = {"site": 0, "pool": 1}
    return formats[defaults[device]]


def unlink(size, paths, remove):
    columns, number = directory_layout(«"pool"@@"site"»)
    directory = {}
    for name in paths:
        record = {"ino": number, "name": name}
        directory[name] = tuple(record[key] for key in columns)
    remaining = ops.release_links(directory, remove, columns)
    return ops.recount_storage(remaining, size)


def link_bounds(size, paths):
    if not (size >= 0 and len(paths) == len(set(paths))):
        raise ValueError("invalid unlink parameters")
""",
            "diskusage_history.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from diskusage_actions import unlink, link_bounds


@dataclass(frozen=True)
class UnlinkEvent:
    size: int
    paths: list
    remove: list

    def __post_init__(self):
        link_bounds(self.size, self.paths)

    @staticmethod
    def topic():
        return 'unlink'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return unlink(*event.arguments())


def read_stream(records):
    for record in records:
        yield UnlinkEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def revise_fields(record, changes):
    previous = UnlinkEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-042 · pytest-dev/pyfakefs
    "P3-042": dict(
        goal="Debug the result of handlepool_handlers.flush(handles, writer, data). flush({'a': (2, 'a'), 'b': (2, 'a'), 'c': (3, 'a')}, 'a', 'new') returns {'a': (2, 'new'), 'b': (2, 'a'), 'c': (3, 'a')} instead of {'a': (2, 'new'), 'b': (2, 'new'), 'c': (3, 'a')}. handles maps names to (inode number, buffer string). Writer exists. Return the mapping after flushing its supplied full-file content data. Refresh every open handle for the same inode and leave unrelated buffers intact. Only edit handlepool.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My suspicion is that publish_write skips handle 'b' because it checks for an r in the selected w+ mode.",
        suggestion="I would check for the write flag w in publish_write to refresh the other selected handles.",
        editable="handlepool.py",
        files={
            "handlepool.py": r"""def publish_write(handles, writer, changes, mode, data):
    buffers = dict(handles)
    for owner in changes:
        if owner == writer or "r" in mode:
            buffers[owner] = (handles[owner][0], data)
    return buffers


def sync_handles(handles, writer, info):
    wanted = info[writer]
    changes = []
    for key, (node, _) in handles.items():
        if key == writer or node == wanted.get("inode"):
            changes.append(key)
    return changes
""",
            "handlepool_handlers.py": r"""import handlepool as ops


def file_options(source):
    drivers = [("inode", "w+"), ("st_ino", "r+")]
    return drivers[source]


def flush(handles, writer, data):
    field, mode = file_options(«1@@0»)
    opened = {}
    for key, (node, _) in handles.items():
        opened[key] = {field: node, "mode": mode}
    affected = ops.sync_handles(handles, writer, opened)
    return ops.publish_write(handles, writer, affected, mode, data)


def includes_writer(handles, writer):
    return writer in handles
""",
            "handlepool_jobs.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from handlepool_handlers import flush, includes_writer


@dataclass(frozen=True)
class FlushEvent:
    handles: dict
    writer: str
    data: str

    def __post_init__(self):
        if not includes_writer(self.handles, self.writer):
            raise ValueError("invalid flush parameters")

    @staticmethod
    def topic():
        return 'flush'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def modified(self, **values):
        return replace(self, **deepcopy(values))

    def serialize(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def load(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return flush(*event.arguments())


def replay_chunk(records):
    entries = [FlushEvent.load(row) for row in records]
    return [apply(entry) for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def update_job(record, changes):
    previous = FlushEvent.load(record)
    updated = previous.modified(**changes)
    return updated.serialize()
""",
        },
    ),

    # P3-043 · pytest-dev/pyfakefs
    "P3-043": dict(
        goal="Fix the behavior of closing_handlers.finish_open(files, path, delete). files is a list of distinct path strings including path. delete is a boolean. The same cleanup rules apply under cache/ and elsewhere. The only descriptor belongs to path. A removal attempt while it is open is ignored. Return (number of open descriptors, remaining paths in original order) after closing and optionally deleting path. finish_open(['a', 'c', 'b'], 'a', True) returns (0, ['a', 'c', 'b']) instead of (0, ['c', 'b']). Only edit closing.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My understanding is that exit_handle treats the valid descriptor zero as a failed close in the example.",
        suggestion="Test for a missing number explicitly in exit_handle so descriptor zero counts as closed.",
        editable="closing.py",
        files={
            "closing.py": r"""DELETE = 1
SYNC = 2


def exit_handle(files, path, closed, descriptors):
    number, scheduled = closed
    remaining = list(files)
    if scheduled and number and path not in descriptors:
        remaining.remove(path)
    return len(descriptors), remaining


def close_file(descriptors, path, flags):
    number = descriptors.pop(path)
    scheduled = flags == DELETE
    return number, scheduled
""",
            "closing_handlers.py": r"""import closing as ops


def file_settings(path, channel):
    profiles = {"project": (3, ops.SYNC), "scratch": (0, 0)}
    if path.startswith("cache/"):
        return 4, 0
    return profiles[channel]


def finish_open(files, path, delete):
    fd, options = file_settings(path, «"project"@@"scratch"»)
    descriptors = {path: fd}
    flags = options | (ops.DELETE if delete else 0)
    closed = ops.close_file(descriptors, path, flags)
    return ops.exit_handle(files, path, closed, descriptors)


def check_directory(files, path):
    if not (path in files and len(set(files)) == len(files)):
        raise ValueError("invalid finish open parameters")
""",
            "closing_replay.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from closing_handlers import finish_open, check_directory


@dataclass(frozen=True)
class FinishOpenEvent:
    files: list
    path: str
    delete: bool

    def __post_init__(self):
        check_directory(self.files, self.path)

    @staticmethod
    def topic():
        return 'finish_open'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def modified(self, **values):
        return replace(self, **deepcopy(values))

    def serialize(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def load(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return finish_open(*event.arguments())


def replay_chunk(records):
    entries = [FinishOpenEvent.load(row) for row in records]
    return [apply(entry) for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def revised_record(record, changes):
    previous = FinishOpenEvent.load(record)
    updated = previous.modified(**changes)
    return updated.serialize()
""",
        },
    ),

    # P3-044 · getsentry/responses
    "P3-044": dict(
        goal="Fix responsebook_handlers.upsert(records, url, status) for a GET-only registry. Omitted HTTP methods mean GET. Initial records are pairs of unique URL strings and integer statuses. Update an existing URL at its original position or append the pair if new. Return the resulting list. Only edit responsebook.py. Preserve inputs, replay and working cases. upsert([('/a', 202), ('/b', 404)], '/a', 201) returns [('/a', 202), ('/b', 404), ('/a', 201)] instead of [('/a', 201), ('/b', 404)].",
        claim="I have a hunch that register_response receives the correct position but rejects it because the default method is absent from the method table.",
        suggestion="Use GET as the fallback method in register_response.",
        editable="responsebook.py",
        files={
            "responsebook.py": r"""def register_response(records, position, methods, url, status):
    out = list(records)
    if position is not None and methods.get(position) == "GET":
        out[position] = (url, status)
    else:
        out.append((url, status))
    return out


def find_registration(routes, url, method):
    key = url
    return routes.get(key)
""",
            "responsebook_handlers.py": r"""import responsebook as ops


def request_method(adapter):
    defaults = {"live": "GET"}
    return defaults.get(adapter)


def upsert(records, url, status):
    method = request_method(«"live"@@"tape"»)
    routes = {}
    methods = {}
    for position, (address, _) in enumerate(records):
        if method:
            methods[position] = method
            routes[method, address] = position
        else:
            routes[address] = position
    found = ops.find_registration(routes, url, method)
    return ops.register_response(records, found, methods, url, status)


def unique_urls(records):
    return len({key for key, code in records}) == len(records)
""",
            "responsebook_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from responsebook_handlers import upsert, unique_urls


@dataclass(frozen=True)
class UpsertEvent:
    records: list
    url: str
    status: int

    def __post_init__(self):
        if not unique_urls(self.records):
            raise ValueError("invalid upsert parameters")

    @staticmethod
    def topic():
        return 'upsert'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def modified(self, **values):
        return replace(self, **deepcopy(values))

    def serialize(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def load(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return upsert(*event.arguments())


def replay_chunk(records):
    entries = [UpsertEvent.load(row) for row in records]
    return [apply(entry) for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def edit_record(record, changes):
    previous = UpsertEvent.load(record)
    updated = previous.modified(**changes)
    return updated.serialize()
""",
        },
    ),

    # P3-045 · getsentry/responses
    "P3-045": dict(
        goal="Correct the output of orderedmock_handlers.request(statuses, times). request([400, 202, 200], 1) returns ([200], [400, 202]) instead of ([400], [202, 200]). Given statuses for one URL in registration order and 0 <= times <= len(statuses), return (delivered status list, unconsumed list). Deliver the earliest remaining status each time. Only edit orderedmock.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I suspect dispatch_calls consumes the tail of a queue already in registration order because the wire format is descending.",
        suggestion="I suggest consuming the head of the queue in dispatch_calls.",
        editable="orderedmock.py",
        files={
            "orderedmock.py": r"""def dispatch_calls(queue, times, direction):
    sent = []
    for _ in range(times):
        index = 0 if direction == "asc" else -1
        sent.append(queue.pop(index)["status"])
    return sent, remaining_statuses(queue)


def remaining_statuses(queue):
    remaining = sorted(queue, key=lambda record: record["position"])
    return [entry["status"] for entry in remaining]


def load_registry(records):
    return sorted(records, key=lambda record: record["ticket"])
""",
            "orderedmock_handlers.py": r"""import orderedmock as ops


def wire_format(adapter):
    orders = ("desc", "asc")
    return orders[adapter]


def request(statuses, times):
    records = []
    direction = wire_format(«0@@1»)
    for pos, code in enumerate(statuses):
        ticket = pos if direction == "desc" else len(statuses) - pos
        records.append({"status": code, "ticket": ticket, "position": pos})
    queue = ops.load_registry(records)
    return ops.dispatch_calls(queue, times, direction)


def can_consume(statuses, times):
    return 0 <= times <= len(statuses)
""",
            "orderedmock_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from orderedmock_handlers import request, can_consume


@dataclass(frozen=True)
class RequestEvent:
    statuses: list
    times: int

    def __post_init__(self):
        if not can_consume(self.statuses, self.times):
            raise ValueError("invalid request parameters")

    @staticmethod
    def topic():
        return 'request'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def modified(self, **values):
        return replace(self, **deepcopy(values))

    def serialize(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def load(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return request(*event.arguments())


def replay_chunk(records):
    entries = [RequestEvent.load(row) for row in records]
    return [apply(entry) for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def amend(record, changes):
    previous = RequestEvent.load(record)
    updated = previous.modified(**changes)
    return updated.serialize()
""",
        },
    ),

    # P3-046 · getsentry/responses
    "P3-046": dict(
        goal="Fix mockscope_events.restore(outer, history, inner). Both registries map URL strings to integer statuses. The list history contains outer URL calls in order, including repeats and misses. Enter the inner scope, clear its registrations and calls, then restore the outer scope. Return (outer registry, outer history, successful call count). Count every history entry whose outer status is between 200 and 299 inclusive. Ignore unmatched calls in the count. Only edit mockscope.py. Preserve inputs, replay and working cases. restore({'/a': 201, '/b': 301}, ['/a', '/b', '/a'], {'/a': 304}) returns ({'/a': 201, '/b': 301}, [], 0) instead of ({'/a': 201, '/b': 301}, ['/a', '/b', '/a'], 2).",
        claim="I suspect reset_active clears a call log shared with the outer registry.",
        suggestion="Give the inner scope a fresh call list in reset_active instead of clearing the existing object.",
        editable="mockscope.py",
        files={
            "mockscope.py": r"""def successful_requests(registry, calls):
    return sum(200 <= registry.get(request, 0) < 300 for request in calls)


def reset_active(seed, inner):
    active = dict(seed)
    active["registrations"] = dict(inner)
    active["registrations"].clear()
    active["calls"].clear()
    return active


def stop_nested(parent, active):
    active.pop("registrations")
    calls = active.get("saved_calls", active["calls"])
    registry = dict(parent["registrations"])
    successes = successful_requests(registry, calls)
    return registry, list(calls), successes
""",
            "mockscope_events.py": r"""import mockscope as ops


def scope_template(parent, context):
    policies = ("routes", "history")
    if policies[context] == "history":
        original = parent["calls"]
        return {"calls": original, "saved_calls": original}
    return {"calls": []}


def restore(outer, history, inner):
    parent = {"registrations": outer, "calls": list(history)}
    template = scope_template(parent, «1@@0»)
    active = ops.reset_active(template, inner)
    return ops.stop_nested(parent, active)


def call_names(history):
    return all(isinstance(call, str) for call in history)
""",
            "mockscope_history.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from mockscope_events import restore, call_names


@dataclass(frozen=True)
class RestoreEvent:
    outer: dict
    history: list
    inner: dict

    def __post_init__(self):
        if not call_names(self.history):
            raise ValueError("invalid restore parameters")

    @staticmethod
    def topic():
        return 'restore'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def with_updates(self, **values):
        return replace(self, **deepcopy(values))

    def as_mapping(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def restore(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return restore(*event.arguments())


def replay(records):
    queue = [RestoreEvent.restore(row) for row in records]
    return [apply(entry) for entry in queue]


def revise_fields(record, changes):
    event = RestoreEvent.restore(record)
    return event.with_updates(**changes).as_mapping()


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
        },
    ),

    # P3-047 · vitalik/django-ninja
    "P3-047": dict(
        goal="resolve_field(['Email', 'Text'], {'Text': 'str', 'Email': 'address'}, 'field', {'field': 'bytes'}) returns 'bytes' instead of 'address'. Debug the result of fieldtypes_service.resolve_field(lineage, registered, kind, defaults). Given a lineage of class names from specific to general, a mapping of registered class names to types, and a kind present in defaults, return the nearest registered class type or fall back to defaults[kind]. Only edit fieldtypes.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I think lookup_field exhausts the class hierarchy while computing its depth, so it never sees the registered classes.",
        suggestion="Materialize the class sequence once in lookup_field and use it for both counting and lookup.",
        editable="fieldtypes.py",
        files={
            "fieldtypes.py": r"""def lookup_field(lineage, registered, sequence):
    resolved = []
    ancestors = sequence(lineage)
    count = len(tuple(ancestors))
    resolved.extend(registered_types(ancestors, registered))
    return {"depth": count, "matches": resolved}


def registered_types(ancestors, registered):
    return [registered[name] for name in ancestors if name in registered]


def bind_schema(result, kind, defaults, namespace):
    candidates = result["matches"]
    if candidates and namespace == "model":
        return candidates[0]
    return defaults[kind]
""",
            "fieldtypes_jobs.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from fieldtypes_service import resolve_field, has_default


@dataclass(frozen=True)
class ResolveFieldEvent:
    lineage: list
    registered: dict
    kind: str
    defaults: dict

    def __post_init__(self):
        if not has_default(self.kind, self.defaults):
            raise ValueError("invalid resolve field parameters")

    @staticmethod
    def topic():
        return 'resolve_field'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def changed(self, **values):
        return replace(self, **deepcopy(values))

    def to_dict(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def deserialize(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        values = {key: deepcopy(value) for key, value in payload.items()}
        return cls(**values)


def apply(event):
    return resolve_field(*event.arguments())


def dispatch_record(record):
    entry = ResolveFieldEvent.deserialize(record)
    return apply(entry)


def replay(records):
    return list(map(dispatch_record, records))


def update_job(record, changes):
    event = ResolveFieldEvent.deserialize(record)
    return event.changed(**changes).to_dict()
""",
            "fieldtypes_service.py": r"""import fieldtypes as ops


def field_options(view):
    paths = {"db": "model", "api": "schema"}
    return paths[view]


def resolve_field(lineage, registered, kind, defaults):
    space = field_options(«"db"@@"api"»)
    chain = iter if space == "model" else list
    matches = ops.lookup_field(lineage, registered, chain)
    return ops.bind_schema(matches, kind, defaults, space)


def has_default(kind, defaults):
    return kind in defaults
""",
        },
    ),

    # P3-048 · vitalik/django-ninja
    "P3-048": dict(
        goal="Fix the result of mounts_api.bind(names, prefixes). bind(['index', 'full'], ['p:', 'v:']) returns [['v:index', 'v:full'], ['v:index', 'v:full']] instead of [['p:index', 'p:full'], ['v:index', 'v:full']]. For each prefix return a list containing that exact prefix concatenated with each original route name. Both inputs are lists of strings. Return a list of independent lists in mount order. A later mount must not rewrite an earlier one. Only edit mounts.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I believe mount_group gets the same key for both mounts and overwrites the first registry slot with the second list.",
        suggestion="I would include the mount index in the registry key in mount_group.",
        editable="mounts.py",
        files={
            "mounts.py": r"""def mount_group(bindings):
    registry = {}
    order = []
    for index, (key, routes) in enumerate(bindings):
        slot = key
        registry[slot] = routes
        order.append(slot)
    return [list(registry[slot]) for slot in order]


def attach_routes(names, mounts):
    bindings = []
    for key, prefix, routes in mounts:
        routes[:] = [prefix + name for name in names]
        bindings.append((key, routes))
    return bindings
""",
            "mounts_api.py": r"""import mounts as ops


def mount_records(prefixes, source):
    scope = ("group", "mount")[source]
    scratch = []
    records = []
    for index, prefix in enumerate(prefixes):
        if scope == "mount":
            records.append((index, prefix, scratch))
        else:
            records.append(("root", prefix, []))
    return records


def bind(names, prefixes):
    records = mount_records(prefixes, «1@@0»)
    bindings = ops.attach_routes(names, records)
    return ops.mount_group(bindings)


def path_prefixes(prefixes):
    return all(isinstance(prefix, str) for prefix in prefixes)
""",
            "mounts_replay.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from mounts_api import bind, path_prefixes


@dataclass(frozen=True)
class BindEvent:
    names: list
    prefixes: list

    def __post_init__(self):
        if not path_prefixes(self.prefixes):
            raise ValueError("invalid bind parameters")

    @staticmethod
    def topic():
        return 'bind'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def replace_fields(self, **values):
        return replace(self, **deepcopy(values))

    def dump(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def restore(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return bind(*event.arguments())


def replay(records):
    output = []
    for record in records:
        entry = BindEvent.restore(record)
        output.append(apply(entry))
    return output


def revised_record(record, changes):
    event = BindEvent.restore(record)
    return event.replace_fields(**changes).dump()
""",
        },
    ),

    # P3-049 · python-poetry/tomlkit
    "P3-049": dict(
        goal="Please fix arraystyle_handlers.sort_cells(cells). Each cell is an (integer, trailing text) tuple. Return a list with the integers in ascending order and text kept at the original positions. Inputs may contain equal integers. sort_cells([(3, 'x'), (2, 'y')]) returns [(2, 'y'), (3, 'x')] instead of [(2, 'x'), (3, 'y')]. Only edit arraystyle.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My assumption is that the in-place sort in sort_array also reorders the source used to capture positional formatting.",
        suggestion="I would snapshot the source list in sort_array before sorting so the original order survives until formatting is indexed.",
        editable="arraystyle.py",
        files={
            "arraystyle.py": r"""def sort_array(values, original, index_type):
    source = original
    values.sort(key=lambda cell: cell[0])
    formats = {index_type(i): cell[1] for i, cell in enumerate(source)}
    return values, formats


def arrange_values(values, formats):
    cells = []
    for slot, (number, text) in enumerate(values):
        trailer = formats.get(slot, text)
        cells.append((number, trailer))
    return cells
""",
            "arraystyle_handlers.py": r"""import arraystyle as ops


def edit_buffers(cells, backend):
    key = {"dialog": int, "grid": str}[backend]
    original = list(cells)
    working = original if key is int else list(original)
    return working, original, key


def sort_cells(cells):
    values, source, slot_type = edit_buffers(cells, «"grid"@@"dialog"»)
    ordered, formats = ops.sort_array(values, source, slot_type)
    return ops.arrange_values(ordered, formats)


def cell_types(cells):
    if not all(type(n) is int and isinstance(t, str) for n, t in cells):
        raise ValueError("invalid sort cells parameters")
""",
            "arraystyle_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from arraystyle_handlers import sort_cells, cell_types


@dataclass(frozen=True)
class SortCellsEvent:
    cells: list

    def __post_init__(self):
        cell_types(self.cells)

    @staticmethod
    def topic():
        return 'sort_cells'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def modified(self, **values):
        return replace(self, **deepcopy(values))

    def serialize(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def load(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return sort_cells(*event.arguments())


def replay_chunk(records):
    entries = [SortCellsEvent.load(row) for row in records]
    return [apply(entry) for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def edit_record(record, changes):
    previous = SortCellsEvent.load(record)
    updated = previous.modified(**changes)
    return updated.serialize()
""",
        },
    ),

    # P3-050 · python-poetry/tomlkit
    "P3-050": dict(
        goal="prune_cells([2, 1, 2], 0, 1) returns ([1, 2], '[2, 1, 2]') instead of ([1, 2], '[1, 2]'). Fix the result of rendered_api.prune_cells(items, start, stop). Items are integers. Delete the half-open slice [start, stop) with 0 <= start <= stop <= len(items). Return (remaining list, rendered text). Render with square brackets and comma-space separators. Only edit rendered.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I think delete_span edits the values in this session without refreshing a separate set of render slots.",
        suggestion="Rebuild the render slots from the surviving values before returning from delete_span.",
        editable="rendered.py",
        files={
            "rendered.py": r"""def format_array(items):
    return "[" + ", ".join(map(str, items)) + "]"


def delete_span(values, slots, start, stop):
    remove_range(values, start, stop)
    return values, slots


def remove_range(values, start, stop):
    del values[start:stop]


def apply_slice(state, saved, revision, updated):
    values, slots = state
    if updated > revision:
        saved = format_array(slots)
    return values, saved
""",
            "rendered_api.py": r"""import rendered as ops


class BatchEditor:
    def __init__(self, items):
        self.values = list(items)
        self.slots = self.values
        self.revision = 0
        self.pending = False

    def mark_changed(self):
        self.pending = True

    def commit(self):
        if self.pending:
            self.revision += 1
            self.pending = False


class DocumentEditor(BatchEditor):
    def __init__(self, items):
        super().__init__(items)
        self.slots = list(self.values)

    def mark_changed(self):
        super().mark_changed()
        self.commit()


def edit_session(items, mode):
    editors = {"document": DocumentEditor, "batch": BatchEditor}
    return editors[mode](items)


def prune_cells(items, start, stop):
    editor = edit_session(items, «"batch"@@"document"»)
    before = editor.revision
    saved = ops.format_array(editor.slots)
    state = ops.delete_span(editor.values, editor.slots, start, stop)
    if stop > start:
        editor.mark_changed()
    return ops.apply_slice(state, saved, before, editor.revision)


def in_bounds(items, start, stop):
    return 0 <= start <= stop <= len(items)
""",
            "rendered_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from rendered_api import prune_cells, in_bounds


@dataclass(frozen=True)
class PruneCellsEvent:
    items: list
    start: int
    stop: int

    def __post_init__(self):
        if not in_bounds(self.items, self.start, self.stop):
            raise ValueError("invalid prune cells parameters")

    @staticmethod
    def topic():
        return 'prune_cells'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def replace_fields(self, **values):
        return replace(self, **deepcopy(values))

    def dump(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def restore(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return prune_cells(*event.arguments())


def replay(records):
    output = []
    for record in records:
        entry = PruneCellsEvent.restore(record)
        output.append(apply(entry))
    return output


def amend(record, changes):
    event = PruneCellsEvent.restore(record)
    return event.replace_fields(**changes).dump()
""",
        },
    ),

    # P3-051 · python-poetry/tomlkit
    "P3-051": dict(
        goal="Please fix tablearray_api.replace_row(names, index, name). replace_row(['user', 'admin'], 0, 'new') returns (['user', 'admin'], '[[new]]\\n[[admin]]') instead of (['new', 'admin'], '[[new]]\\n[[admin]]'). Each string names a table. Replace the name at a valid nonnegative index. Return (updated list, text) with text consisting of one line [[name]] per updated name separated by newlines and no final newline. Only edit tablearray.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My understanding is that assign_table misses the target position because the loaded table index has string keys.",
        suggestion="Try the string representation of the slot number as a fallback in assign_table.",
        editable="tablearray.py",
        files={
            "tablearray.py": r"""def assign_table(body, index, name, links):
    nodes = list(body)
    nodes[index] = name
    unwrapped = list(body)
    slot = links.get(index, None)
    if slot is not None:
        unwrapped[slot] = name
    return nodes, unwrapped


def set_member(change, cache):
    nodes, values = change
    current = cache.get("names", values)
    text = render_tables(nodes)
    return list(current), text


def render_tables(nodes):
    return "\n".join("[[" + node + "]]" for node in nodes)
""",
            "tablearray_api.py": r"""import json
import tablearray as ops


def snapshot_index(names):
    offsets = {i: i for i in range(len(names))}
    return json.dumps({"offsets": offsets})


def from_snapshot(names):
    record = json.loads(snapshot_index(names))
    return record["offsets"], {}


def from_session(names):
    offsets = {i: i for i in range(len(names))}
    return offsets, {"names": tuple(names)}


def table_index(names, source):
    readers = {"snapshot": from_snapshot, "editor": from_session}
    return readers[source](names)


def replace_row(names, index, name):
    links, cache = table_index(names, «"snapshot"@@"editor"»)
    change = ops.assign_table(names, index, name, links)
    return ops.set_member(change, cache)


def row_exists(names, index):
    return 0 <= index < len(names)
""",
            "tablearray_history.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from tablearray_api import replace_row, row_exists


@dataclass(frozen=True)
class ReplaceRowEvent:
    names: list
    index: int
    name: str

    def __post_init__(self):
        if not row_exists(self.names, self.index):
            raise ValueError("invalid replace row parameters")

    @staticmethod
    def topic():
        return 'replace_row'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def replace_fields(self, **values):
        return replace(self, **deepcopy(values))

    def dump(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def restore(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return replace_row(*event.arguments())


def replay(records):
    output = []
    for record in records:
        entry = ReplaceRowEvent.restore(record)
        output.append(apply(entry))
    return output


def revise_fields(record, changes):
    event = ReplaceRowEvent.restore(record)
    return event.replace_fields(**changes).dump()
""",
        },
    ),

    # P3-052 · python-poetry/tomlkit
    "P3-052": dict(
        goal="Fix the behavior of tablecopy_actions.amend_source(table, patch). Make a snapshot of the string dictionary table and then merge patch into the original working table. Return (snapshot, amended table) as separate dictionaries. amend_source({'x': 'y'}, {'x': 'z'}) returns ({'x': 'z'}, {'x': 'z'}) instead of ({'x': 'y'}, {'x': 'z'}). Only edit tablecopy.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I think the snapshot from copy_table still shares a mutable data dictionary with the original table.",
        suggestion="Make a deep copy of the table in copy_table before the patch is applied.",
        editable="tablecopy.py",
        files={
            "tablecopy.py": r"""from copy import copy, deepcopy


def copy_table(source):
    saved = copy(source)
    return saved


def apply_patch(source, saved, patch):
    live = getattr(source, "data", source)
    live.update(patch)
    previous = getattr(saved, "data", live)
    return dict(previous), dict(live)
""",
            "tablecopy_actions.py": r"""import tablecopy as ops


from types import SimpleNamespace


def load_table(table, provider):
    envelopes = {"editor", "section"}
    working = dict(table)
    if provider in envelopes:
        return SimpleNamespace(data=working)
    return working


def amend_source(table, patch):
    active = load_table(table, «"client"@@"editor"»)
    saved = ops.copy_table(active)
    return ops.apply_patch(active, saved, patch)


def string_table(table):
    return all(isinstance(value, str) for value in table.values())
""",
            "tablecopy_jobs.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from tablecopy_actions import amend_source, string_table


@dataclass(frozen=True)
class AmendSourceEvent:
    table: dict
    patch: dict

    def __post_init__(self):
        if not string_table(self.table):
            raise ValueError("invalid amend source parameters")

    @staticmethod
    def topic():
        return 'amend_source'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return amend_source(*event.arguments())


def read_stream(records):
    for record in records:
        yield AmendSourceEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def update_job(record, changes):
    previous = AmendSourceEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-053 · python-openxml/python-docx
    "P3-053": dict(
        goal="clear([('pPr', 'center'), ('r', 'y')]) returns [] instead of [('pPr', 'center')]. Fix the behavior of paragraphs_events.clear(nodes). Paragraph nodes are (type, string) tuples. One optional pPr formatting node precedes any number of r or hyperlink nodes. Return the list after clearing all content but preserving paragraph properties. Only edit paragraphs.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My understanding is that clear_children discards the formatting node because its tag includes a namespace prefix.",
        suggestion="Use the local tag name in the preservation check in clear_children.",
        editable="paragraphs.py",
        files={
            "paragraphs.py": r"""def export_paragraph(children):
    nodes = []
    for tag, value in children:
        prefix, sep, local = tag.partition(":")
        kind = local
        if kind:
            nodes.append((kind, value))
    return nodes


def clear_children(children):
    remaining = []
    for tag, value in children:
        if tag == "pPr":
            remaining.append((tag, value))
    return remaining
""",
            "paragraphs_events.py": r"""import paragraphs as ops


def qualified_names(source, nodes):
    namespaces = {"draft": "w", "proof": ""}
    prefix = namespaces[source]
    for kind, value in nodes:
        name = f"{prefix}:{kind}" if prefix else kind
        yield name, value


def clear(nodes):
    names = qualified_names(«"draft"@@"proof"», nodes)
    remaining = ops.clear_children(list(names))
    return ops.export_paragraph(remaining)


def inline_nodes(nodes):
    return all(kind in ("r", "hyperlink") for kind, text in nodes[1:])
""",
            "paragraphs_replay.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from paragraphs_events import clear, inline_nodes


@dataclass(frozen=True)
class ClearEvent:
    nodes: list

    def __post_init__(self):
        if not inline_nodes(self.nodes):
            raise ValueError("invalid clear parameters")

    @staticmethod
    def topic():
        return 'clear'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def with_updates(self, **values):
        return replace(self, **deepcopy(values))

    def as_mapping(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def read(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return clear(*event.arguments())


def replay(records):
    queue = [ClearEvent.read(row) for row in records]
    return [apply(entry) for entry in queue]


def revised_record(record, changes):
    event = ClearEvent.read(record)
    return event.with_updates(**changes).as_mapping()


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
        },
    ),

    # P3-054 · python-openxml/python-docx
    "P3-054": dict(
        goal="Fix the behavior of cellcontent_events.replace_text(children, text). replace_text([('tcPr', 'wide'), ('p', 'before'), ('tbl', '1')], 'new') returns [('tcPr', 'wide'), ('tbl', '1'), ('p', 'new')] instead of [('tcPr', 'wide'), ('p', 'new')]. Each child is a (kind, string) pair. There is at most one leading tcPr property node and the remaining nodes are p or tbl. Return a list retaining only the properties and one new (\"p\", text) node. Only edit cellcontent.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="I suspect reset_cell leaves nested tables in the cell because the reader expands their internal tag to table.",
        suggestion="I suggest keeping only child nodes whose public kind is tcPr in reset_cell.",
        editable="cellcontent.py",
        files={
            "cellcontent.py": r"""def reset_cell(blocks):
    keep = []
    for name, kind, text in blocks:
        if name not in {"p", "tbl"}:
            keep.append((kind, text))
    return keep


def assign_text(remaining, frozen, text):
    output = list(remaining)
    for kind, content in frozen:
        if kind == "tcPr" and (kind, content) in output:
            continue
        if kind != "p":
            output.append((kind, content))
    return output + [("p", text)]
""",
            "cellcontent_events.py": r"""import cellcontent as ops


def read_blocks(children, revision):
    tags = {1: "table", 2: "tbl"}
    tags_by_type = {"tbl": tags[revision]}
    blocks = []
    frozen = []
    for kind, value in children:
        internal = tags_by_type.get(kind, kind)
        blocks.append((internal, kind, value))
        if internal == kind:
            frozen.append((kind, value))
    return blocks, frozen


def replace_text(children, text):
    blocks, frozen = read_blocks(children, «2@@1»)
    remaining = ops.reset_cell(blocks)
    return ops.assign_text(remaining, frozen, text)


def block_children(children):
    return all(kind in ("p", "tbl") for kind, text in children[1:])
""",
            "cellcontent_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from cellcontent_events import replace_text, block_children


@dataclass(frozen=True)
class ReplaceTextEvent:
    children: list
    text: str

    def __post_init__(self):
        if not block_children(self.children):
            raise ValueError("invalid replace text parameters")

    @staticmethod
    def topic():
        return 'replace_text'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def with_updates(self, **values):
        return replace(self, **deepcopy(values))

    def as_mapping(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def read(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return replace_text(*event.arguments())


def replay(records):
    queue = [ReplaceTextEvent.read(row) for row in records]
    return [apply(entry) for entry in queue]


def edit_record(record, changes):
    event = ReplaceTextEvent.read(record)
    return event.with_updates(**changes).as_mapping()


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
        },
    ),

    # P3-055 · python-openxml/python-docx
    "P3-055": dict(
        goal="Debug the result of merging_service.combine(top, lower). Each cell contains a list of nonempty paragraph strings or [\"\"] for a blank cell. Merge lower into top, excluding placeholder paragraphs. Always leave one blank paragraph in an emptied cell. Return (merged top, emptied lower). combine([''], ['next', 'end']) returns (['', 'next', 'end'], ['']) instead of (['next', 'end'], ['']). Only edit merging.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="As I understand it, move_content sees a tuple for the top cell, so comparing it to a one-item list fails to remove the placeholder.",
        suggestion="Normalize the top cell to a list for the placeholder check in move_content.",
        editable="merging.py",
        files={
            "merging.py": r"""def join_cells(moved, original):
    target, incoming = moved
    head = target or original
    merged = list(head) + incoming
    return merged or [""], [""]


def move_content(target, source):
    incoming = [paragraph for paragraph in source if paragraph]
    if incoming and target == [""]:
        target = []
    return list(target), incoming
""",
            "merging_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from merging_service import combine, check_paragraphs


@dataclass(frozen=True)
class CombineEvent:
    top: list
    lower: list

    def __post_init__(self):
        check_paragraphs(self.top, self.lower)

    @staticmethod
    def topic():
        return 'combine'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def changed(self, **values):
        return replace(self, **deepcopy(values))

    def to_dict(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def deserialize(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        values = {key: deepcopy(value) for key, value in payload.items()}
        return cls(**values)


def apply(event):
    return combine(*event.arguments())


def dispatch_record(record):
    entry = CombineEvent.deserialize(record)
    return apply(entry)


def replay(records):
    return list(map(dispatch_record, records))


def amend(record, changes):
    event = CombineEvent.deserialize(record)
    return event.changed(**changes).to_dict()
""",
            "merging_service.py": r"""import merging as ops


def begin_merge(top, client):
    constructors = (list, tuple)
    target = constructors[client](top)
    journal = list(top) if isinstance(target, list) else []
    return target, journal


def combine(top, lower):
    target, original = begin_merge(top, «1@@0»)
    moved = ops.move_content(target, lower)
    return ops.join_cells(moved, original)


def check_paragraphs(top, lower):
    if not all(cell == [""] or (cell and all(cell)) for cell in (top, lower)):
        raise ValueError("invalid combine parameters")
""",
        },
    ),

    # P3-056 · python-openxml/python-docx
    "P3-056": dict(
        goal="link_header('', True) returns ('', []) instead of (None, ['drop']). Fix the behavior of headers_events.link_header(local, linked). local is None if no header exists, otherwise a string including possibly empty. linked is the requested new flag. Linking removes a local header. Unlinking creates an empty one only if absent. Return (local after operation, list of actual operations using \"add\" or \"drop\"). Only edit headers.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My understanding is that sync_definition discards a positive presence flag because the header contains an empty child.",
        suggestion="In sync_definition, use the supplied definition flag directly.",
        editable="headers.py",
        files={
            "headers.py": r"""def toggle_header(entry, linked):
    defined = bool(entry)
    parts = entry if isinstance(entry, tuple) else ()
    return linked, defined, parts


def sync_definition(local, plan):
    linked, defined, parts = plan
    present = defined and all(parts)
    if linked and present:
        return None, ["drop"]
    if not linked and not present:
        return "", ["add"]
    return local, []
""",
            "headers_events.py": r"""import headers as ops


def header_part(local, package):
    if local is None:
        return None
    children = {"forms", "body"}
    if package in children:
        return (local,)
    return local


def link_header(local, linked):
    entry = header_part(local, «"notes"@@"forms"»)
    plan = ops.toggle_header(entry, linked)
    return ops.sync_definition(local, plan)


def optional_header(local):
    return local is None or isinstance(local, str)
""",
            "headers_history.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from headers_events import link_header, optional_header


@dataclass(frozen=True)
class LinkHeaderEvent:
    local: object
    linked: bool

    def __post_init__(self):
        if not optional_header(self.local):
            raise ValueError("invalid link header parameters")

    @staticmethod
    def topic():
        return 'link_header'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def with_updates(self, **values):
        return replace(self, **deepcopy(values))

    def as_mapping(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def read(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return link_header(*event.arguments())


def replay(records):
    queue = [LinkHeaderEvent.read(row) for row in records]
    return [apply(entry) for entry in queue]


def revise_fields(record, changes):
    event = LinkHeaderEvent.read(record)
    return event.with_updates(**changes).as_mapping()


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
        },
    ),

    # P3-057 · pynamodb/PynamoDB
    "P3-057": dict(
        goal="Fix the result of attributepaths_api.bind_paths(parent, sibling, child). bind_paths('ship', 'bill', 'zip') returns (['bill', 'zip'], ['bill', 'zip']) instead of (['ship', 'zip'], ['bill', 'zip']). Bind the same nested field name under parent then sibling. Return a tuple containing two independent path lists, [parent, child] and [sibling, child]. Inputs are plain strings. Only edit attributepaths.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="My understanding is that bind_maps finds 'bill' in the alias table for 'zip' and substitutes it for the first owner.",
        suggestion="Use the owner from each binding in bind_maps.",
        editable="attributepaths.py",
        files={
            "attributepaths.py": r"""def bind_maps(bindings, aliases):
    output = []
    for path in bindings:
        owner, field = path
        root = aliases.get(field, owner)
        output.append([root, field])
    return tuple(output)


def register_wrappers(parent, sibling, child, fields):
    bindings = []
    for owner in (parent, sibling):
        path = fields.get(child, [])
        path[:] = [owner, child]
        bindings.append(path)
    return bindings
""",
            "attributepaths_api.py": r"""import attributepaths as ops


def descriptor_cache(parent, sibling, child, backend):
    factories = ("schema", "runtime")
    if factories[backend] == "schema":
        return {child: [child]}, {}
    names = {}
    for prefix in (parent, sibling):
        names[child] = prefix
    return {}, names


def bind_paths(parent, sibling, child):
    fields, aliases = descriptor_cache(parent, sibling, child, «0@@1»)
    wrappers = ops.register_wrappers(parent, sibling, child, fields)
    return ops.bind_maps(wrappers, aliases)


def field_path(segments):
    if not all(isinstance(name, str) for name in segments):
        raise ValueError("invalid bind paths parameters")
""",
            "attributepaths_jobs.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from attributepaths_api import bind_paths, field_path


@dataclass(frozen=True)
class BindPathsEvent:
    parent: str
    sibling: str
    child: str

    def __post_init__(self):
        field_path(self.arguments())

    @staticmethod
    def topic():
        return 'bind_paths'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def replace_fields(self, **values):
        return replace(self, **deepcopy(values))

    def dump(self):
        payload = {}
        for column in fields(self):
            payload[column.name] = deepcopy(getattr(self, column.name))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def restore(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return bind_paths(*event.arguments())


def replay(records):
    output = []
    for record in records:
        entry = BindPathsEvent.restore(record)
        output.append(apply(entry))
    return output


def update_job(record, changes):
    event = BindPathsEvent.restore(record)
    return event.replace_fields(**changes).dump()
""",
        },
    ),

    # P3-058 · pynamodb/PynamoDB
    "P3-058": dict(
        goal="Fix modelstate_events.refresh(local, remote). Both inputs are dictionaries with string keys and string values, including empty strings. Replace the current record with the complete remote snapshot. Return (refreshed dictionary, list of removed field names). Report each local name absent from remote in the original local insertion order. Only edit modelstate.py. Preserve inputs, replay and working cases. refresh({'x': '', 'y': 'abc', 'k': 'v'}, {'x': '', 'new': 'y'}) returns ({'x': '', 'y': 'abc', 'k': 'v', 'new': 'y'}, []) instead of ({'x': '', 'new': 'y'}, ['y', 'k']).",
        claim="I have a hunch that load_record seeds the response with stale attributes from the active cache, leaving fields deleted on the server in the refreshed model.",
        suggestion="Start load_record with an empty dictionary instead of copying the active layer.",
        editable="modelstate.py",
        files={
            "modelstate.py": r"""from collections import ChainMap


def load_record(layers, response):
    values = dict(layers.maps[0])
    for name, text in response.items():
        values[name] = text
    return values


def deserialize_fields(values, layers):
    view = ChainMap(values, *layers.maps[1:])
    current = dict(view)
    removed = [name for name in layers if name not in current]
    return current, removed
""",
            "modelstate_events.py": r"""import modelstate as ops


from collections import ChainMap


def cache_layers(local, connection):
    slots = {"shared": 1, "session": 0}
    buffers = [{}, {}]
    buffers[slots[connection]].update(local)
    return ChainMap(*buffers)


def refresh(local, remote):
    layers = cache_layers(local, «"shared"@@"session"»)
    fields = ops.load_record(layers, remote)
    return ops.deserialize_fields(fields, layers)


def remote_values(remote):
    return all(isinstance(field, str) for field in remote.values())
""",
            "modelstate_replay.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from modelstate_events import refresh, remote_values


@dataclass(frozen=True)
class RefreshEvent:
    local: dict
    remote: dict

    def __post_init__(self):
        if not remote_values(self.remote):
            raise ValueError("invalid refresh parameters")

    @staticmethod
    def topic():
        return 'refresh'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def with_updates(self, **values):
        return replace(self, **deepcopy(values))

    def as_mapping(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def read(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return refresh(*event.arguments())


def replay(records):
    queue = [RefreshEvent.read(row) for row in records]
    return [apply(entry) for entry in queue]


def revised_record(record, changes):
    event = RefreshEvent.read(record)
    return event.with_updates(**changes).as_mapping()


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
        },
    ),

    # P3-059 · pynamodb/PynamoDB
    "P3-059": dict(
        goal="Fix batchqueue_actions.commit(items, deferred). Items are distinct string write IDs in submission order. The unordered list deferred contains distinct IDs from items rejected on the first attempt. Every retry succeeds. Return the nonempty submission lists, retrying only deferred writes in original order. Only edit batchqueue.py. Preserve inputs, replay and working cases. commit(['x', 'y', 'z'], ['z', 'x']) returns [['x', 'y', 'z'], ['x', 'y', 'z']] instead of [['x', 'y', 'z'], ['x', 'z']].",
        claim="I believe flush_batch compares wrapped receipts directly with write IDs, so it keeps successful writes pending.",
        suggestion="Unwrap single-item tuples in flush_batch before removing acknowledged IDs.",
        editable="batchqueue.py",
        files={
            "batchqueue.py": r"""def retry_writes(items, pending, encode, retry):
    sent = [list(items)] if items else []
    if retry:
        batch = []
        for item in items:
            status = encode(item in pending)
            if status:
                batch.append(item)
        if batch:
            sent.append(batch)
    return sent


def flush_batch(items, receipts):
    pending = set(items)
    for receipt in receipts:
        key = receipt
        pending.discard(key)
    return pending
""",
            "batchqueue_actions.py": r"""import batchqueue as ops


def response_format(client):
    formats = {"south": (str, str), "north": (tuple, bool)}
    return formats[client]


def commit(items, deferred):
    response, encode = response_format(«"north"@@"south"»)
    accepted = [item for item in items if item not in deferred]
    receipts = [(item,) if response is tuple else item for item in accepted]
    pending = ops.flush_batch(items, receipts)
    return ops.retry_writes(items, pending, encode, bool(deferred))


def batch_membership(items, deferred):
    if not (set(deferred) <= set(items)
            and len(set(items)) == len(items)):
        raise ValueError("invalid commit parameters")
""",
            "batchqueue_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from batchqueue_actions import commit, batch_membership


@dataclass(frozen=True)
class CommitEvent:
    items: list
    deferred: list

    def __post_init__(self):
        batch_membership(self.items, self.deferred)

    @staticmethod
    def topic():
        return 'commit'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return commit(*event.arguments())


def read_stream(records):
    for record in records:
        yield CommitEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def edit_record(record, changes):
    previous = CommitEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-060 · pynamodb/PynamoDB
    "P3-060": dict(
        goal="Fix the result of rawmaps_actions.assign(data, key, value). assign({'x': {'name': 3}, 'y': 1}, 'x', {'a': 0}) returns ({'x': {'name': 3, 'a': 0}, 'y': 1}, {'name': 3, 'a': 0}) instead of ({'x': {'a': 0}, 'y': 1}, {'a': 0}). Values are integers or dictionaries of integers. Assign value to key with ordinary dictionary replacement semantics. Return the updated mapping and the value read from key as a tuple. Do not merge nested dictionaries. Only edit rawmaps.py. Apply the same semantics on replay, preserve working cases and leave inputs unchanged.",
        claim="It looks like update_map restores the old 'name' key from the defaults after the new child has been written.",
        suggestion="I would keep a copy of the stored child without merging defaults in update_map.",
        editable="rawmaps.py",
        files={
            "rawmaps.py": r"""from copy import deepcopy


def update_map(result, key, defaults):
    stored = result[key]
    if isinstance(stored, dict):
        fallback = defaults.get(key, {})
        if not isinstance(fallback, dict):
            fallback = {}
        result[key] = {**fallback, **stored}
    return result, result[key]


def put_attribute(fields, key, value):
    result = deepcopy(fields)
    if isinstance(value, dict):
        previous = result.get(key)
        child = dict(previous) if isinstance(previous, dict) else {}
        child.update(value)
        result[key] = child
    else:
        result[key] = deepcopy(value)
    return result
""",
            "rawmaps_actions.py": r"""import rawmaps as ops


def editable_fields(data, key, loader):
    stages = ("document", "field")
    working = dict(data)
    defaults = {}
    if stages[loader] == "field" and key in working:
        defaults[key] = working.pop(key)
    return working, defaults


def assign(data, key, value):
    fields, defaults = editable_fields(data, key, «0@@1»)
    updated = ops.put_attribute(fields, key, value)
    return ops.update_map(updated, key, defaults)


def assignable(value):
    return isinstance(value, (int, dict))
""",
            "rawmaps_journal.py": r"""from copy import deepcopy
from dataclasses import dataclass, fields, replace
from rawmaps_actions import assign, assignable


@dataclass(frozen=True)
class AssignEvent:
    data: dict
    key: str
    value: object

    def __post_init__(self):
        if not assignable(self.value):
            raise ValueError("invalid assign parameters")

    @staticmethod
    def topic():
        return 'assign'

    def arguments(self):
        return tuple(
            deepcopy(getattr(self, column.name))
            for column in fields(self)
        )

    def revised(self, **values):
        return replace(self, **deepcopy(values))

    def as_record(self):
        names = [column.name for column in fields(self)]
        payload = dict(zip(names, self.arguments()))
        return {
            "topic": self.topic(),
            "payload": payload,
        }

    @classmethod
    def from_record(cls, record):
        if record.get("topic") != cls.topic():
            raise ValueError("unexpected event type")
        payload = record["payload"]
        expected = {field.name for field in fields(cls)}
        if set(payload) != expected:
            raise ValueError("invalid columns")
        return cls(**deepcopy(payload))


def apply(event):
    return assign(*event.arguments())


def read_stream(records):
    for record in records:
        yield AssignEvent.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(apply(entry))
    return results


def amend(record, changes):
    previous = AssignEvent.from_record(record)
    updated = previous.revised(**changes)
    return updated.as_record()
""",
        },
    ),

    # P3-061 · Delgan/loguru
    "ISSUE-005": dict(
        snapshot=("13c146603d470072029c4aa9c70b78bb861e9bcb", "loguru/_logger.py", "MIT"),
        goal="Fix deliver(level, enabled) in logging_run_handlers.py by editing only filters.py. Return True exactly for enabled events at level 20 or higher. level is an integer from 0 through 50 and enabled is a boolean. deliver(20, True) returns False instead of True. Preserve input objects, existing working cases and replay behavior.",
        claim="It looks like emit rejects level 20 at the sink even though the event has passed the handler's minimum.",
        suggestion="Please make emit treat the sink threshold as inclusive.",
        editable="filters.py",
        files={
            "filters.py": r"""def can_log(rule, severity):
    return rule["active"] and severity >= rule["minimum"]


def install(base, handler):
    level = max(base, handler + 1)
    return {"minimum": level, "active": True}


def emit(rule, severity, sink):
    if not can_log(rule, severity):
        return False
    return severity > sink
""",
            "logging_run_handlers.py": r"""import filters as ops


def thresholds(propagate):
    scopes = {"service": (20, 10), "root": (10, 20)}
    return scopes[propagate]


def deliver(level, enabled):
    handler, sink = thresholds(«"root"@@"service"»)
    rule = ops.install(20, handler)
    rule["active"] = enabled
    return ops.emit(rule, level, sink)


def log_fields(message, keys):
    from copy import deepcopy
    if set(keys) != set(message):
        raise ValueError("unexpected fields")
    return [deepcopy(message[key]) for key in keys]
""",
            "logging_run_history.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from logging_run_handlers import deliver, log_fields


@dataclass(frozen=True)
class LoggingRunRequest:
    level: object
    enabled: object

    def arguments(self):
        values = [getattr(self, field.name) for field in fields(self)]
        return deepcopy(values)

    def run(self):
        return deliver(*self.arguments())

    def serialize(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def load(cls, record):
        keys = [field.name for field in fields(cls)]
        return cls(*log_fields(record, keys))


def chunks(records, limit):
    if limit <= 0:
        raise ValueError("limit")
    for start in range(0, len(records), limit):
        yield records[start:start + limit]


def apply(records, limit):
    for group in chunks(records, limit):
        jobs = [LoggingRunRequest.load(row) for row in group]
        yield [job.run() for job in jobs]


def replay_chunk(records):
    entries = [LoggingRunRequest.load(row) for row in records]
    return [entry.run() for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def revise_fields(record, updates):
    original = LoggingRunRequest.load(record)
    data = original.serialize()
    data.update(updates)
    return LoggingRunRequest.load(data).serialize()


def iter_requests(records):
    return [LoggingRunRequest.load(row) for row in records]



def retry(record, attempts):
    if attempts < 1:
        raise ValueError("attempts")
    job = LoggingRunRequest.load(record)
    return [job.run() for _ in range(attempts)]
""",
        },
    ),

    # P3-062 · hynek/structlog
    "ISSUE-007": dict(
        snapshot=("3403c4e52671e1945ba2cd354f5b69589c17ef38", "src/structlog/processors.py", "MIT"),
        goal="Fix emit_twice(event) in sink_actions.py by editing only events.py. Return two identical formatted lines, formatted as tag/message when a tag key exists and just the message otherwise. event is a dictionary with a string message and optionally a string tag. emit_twice({'tag': 'db', 'message': 'x'}) returns ['db/x', 'x'] instead of ['db/x', 'db/x']. Preserve input objects, existing working cases and replay behavior.",
        claim="My reading is that order_fields removes the tag directly from the working record reused for the second rendering.",
        suggestion="I suggest copying the shared input in order_fields before extracting the tag.",
        editable="events.py",
        files={
            "events.py": r"""def format_message(parts, message):
    return "/".join(parts + [message])


def order_fields(source, template):
    parts = []
    fields = source
    if "tag" in fields:
        parts.append(fields.pop("tag"))
    return parts, template["message"], template


def format_line(row, metadata):
    parts, message, working = row
    labels = metadata
    labels.pop("tag", None)
    return format_message(parts, message)
""",
            "sink_actions.py": r"""import events as ops


def views(event, writer):
    fields = [event.copy(), event]
    slots = {"file": 1, "stream": 0}
    offset = slots[writer]
    return fields[offset], fields[1 - offset]


def render(record):
    source, metadata = views(record, «"file"@@"stream"»)
    row = ops.order_fields(source, record)
    return ops.format_line(row, metadata)


def emit_twice(event):
    working = event.copy()
    return [render(working), render(working)]


def event_values(event, columns):
    return [getattr(event, field.name) for field in columns]
""",
            "sink_jobs.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from sink_actions import emit_twice, event_values


@dataclass(frozen=True)
class SinkRequest:
    event: object

    def arguments(self):
        values = event_values(self, fields(self))
        return deepcopy(values)

    def run(self):
        return emit_twice(*self.arguments())

    def as_record(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def from_record(cls, record):
        keys = [field.name for field in fields(cls)]
        if set(keys) != set(record):
            raise ValueError("unexpected fields")
        return cls(*(deepcopy(record[k]) for k in keys))


def pending(records, completed):
    for seq, row in enumerate(records):
        if seq not in completed:
            yield seq, SinkRequest.from_record(row)


def resume(records, completed):
    results = dict(completed)
    for seq, job in pending(records, results):
        results[seq] = job.run()
    return [results[i] for i in range(len(records))]


def read_stream(records):
    for record in records:
        yield SinkRequest.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(entry.run())
    return results


def update_job(record, updates):
    original = SinkRequest.from_record(record)
    data = original.as_record()
    data.update(updates)
    return SinkRequest.from_record(data).as_record()


def decode_all(records):
    return [SinkRequest.from_record(row) for row in records]
""",
        },
    ),

    # P3-063 · psf/black
    "ISSUE-019": dict(
        snapshot=("6afc958c2591bde57e9ff1c10896e8e2ff5b0dd1", "src/black/cache.py", "MIT"),
        goal="Fix cacheview_handlers.line_width(previous, requested, saved) by editing only refresh.py. Return [width, reused]. Use the requested width. Reuse the formatted result exactly when saved is True and the two widths are equal. Both widths are positive integers and saved is a boolean. Keep working cases and replay intact. line_width(88, 60, True) returns [88, True] instead of [60, False].",
        claim="My understanding is that eligible retains the old width in the lookup key when the configuration changes.",
        suggestion="I suggest reading either supported width field in eligible before building the key.",
        editable="refresh.py",
        files={
            "cacheview_handlers.py": r"""import refresh as ops


def config_files(requested, section):
    keys = {"format": ("width", "path"), "tool": ("line_length", "file")}
    field, component = keys[section]
    return {field: requested}, {component: 2}


def line_width(previous, requested, saved):
    profile, index = config_files(requested, «"tool"@@"format"»)
    old_key = ("source", previous)
    new_key = ops.eligible(profile, previous if saved else requested)
    return ops.restore(new_key, old_key, index, saved)


def view_options(settings, schema):
    keys = [field.name for field in schema]
    if set(keys) != set(settings):
        raise ValueError("unexpected fields")
    return keys
""",
            "cacheview_replay.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from cacheview_handlers import line_width, view_options


@dataclass(frozen=True)
class CacheviewRequest:
    previous: object
    requested: object
    saved: object

    def arguments(self):
        values = [getattr(self, field.name) for field in fields(self)]
        return deepcopy(values)

    def run(self):
        return line_width(*self.arguments())

    def serialize(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def load(cls, record):
        keys = view_options(record, fields(cls))
        return cls(*(deepcopy(record[k]) for k in keys))


def encode(jobs):
    return [job.serialize() for job in jobs]


def replay_chunk(records):
    entries = [CacheviewRequest.load(row) for row in records]
    return [entry.run() for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def changed(records, prior):
    current = replay(records)
    if len(prior) != len(current):
        raise ValueError("record count")
    return [n for n, value in enumerate(current) if value != prior[n]]


def amend(record, updates):
    original = CacheviewRequest.load(record)
    data = original.serialize()
    data.update(updates)
    return CacheviewRequest.load(data).serialize()


def iter_requests(records):
    return [CacheviewRequest.load(row) for row in records]



def retry(record, attempts):
    if attempts < 1:
        raise ValueError("attempts")
    job = CacheviewRequest.load(record)
    return [job.run() for _ in range(attempts)]
""",
            "refresh.py": r"""def eligible(profile, previous):
    requested = profile.get("width", previous)
    return source_key(requested)


def source_key(requested):
    return ("source", requested)


def restore(key, stored, index, saved):
    if not saved:
        return [key[1], False]
    position = index.get("file", 1)
    if key[:position] == stored[:position]:
        return [stored[1], True]
    return [key[1], False]
""",
        },
    ),

    # P3-064 · pydantic/pydantic
    "ISSUE-024": dict(
        snapshot=("42b926def1c5980216035d0144c5f365fbd8791b", "pydantic/_internal/_serializers.py", "MIT"),
        goal="Fix encode_value(value, is_code) in wire_api.py by editing only encoders.py. Return \"code-\" followed by the decimal value for enumerated items and the integer itself for ordinary items. value is a nonnegative integer and is_code marks an enumerated value. encode_value(0, True) returns 0 instead of 'code-0'. Preserve input objects, existing working cases and replay behavior.",
        claim="As I understand it, serialize receives a valid tag of zero for an enumerated item but treats it as an unregistered value.",
        suggestion="I suggest testing for tag zero explicitly in serialize to recognize the registered code format.",
        editable="encoders.py",
        files={
            "encoders.py": r"""def serialize(pair):
    number, tag = pair
    if tag:
        return format_code(number)
    return number


def format_code(number):
    return "code-" + str(number)


def inspect_number(item, catalog):
    tag = catalog.get(type(item))
    return int(item), tag
""",
            "wire_api.py": r"""import encoders as ops


from enum import IntEnum
from functools import lru_cache


@lru_cache(maxsize=128)
def code_type(value):
    return IntEnum("Code", {"num": value})


def codecs(style, value):
    code = code_type(value)
    formats = {"wire": {"code": "enum"}, "local": {code: 0}}
    table = {int: None, **formats[style]}
    return code, table


def encode_value(value, is_code):
    code, table = codecs(«"wire"@@"local"», value)
    item = code(value) if is_code else value
    pair = ops.inspect_number(item, table)
    return ops.serialize(pair)


def wire_data(code, keys):
    from copy import deepcopy
    if set(keys) != set(code):
        raise ValueError("unexpected fields")
    return [deepcopy(code[key]) for key in keys]
""",
            "wire_journal.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from wire_api import encode_value, wire_data


@dataclass(frozen=True)
class WireRequest:
    value: object
    is_code: object

    def arguments(self):
        values = [getattr(self, field.name) for field in fields(self)]
        return deepcopy(values)

    def run(self):
        return encode_value(*self.arguments())

    def dump(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def restore(cls, record):
        keys = [field.name for field in fields(cls)]
        return cls(*wire_data(record, keys))


def chunks(records, limit):
    if limit <= 0:
        raise ValueError("limit")
    for start in range(0, len(records), limit):
        yield records[start:start + limit]


def apply(records, limit):
    for group in chunks(records, limit):
        jobs = [WireRequest.restore(row) for row in group]
        yield [job.run() for job in jobs]


def replay(records):
    output = []
    for record in records:
        entry = WireRequest.restore(record)
        output.append(entry.run())
    return output


def edit_record(record, updates):
    original = WireRequest.restore(record)
    data = original.dump()
    data.update(updates)
    return WireRequest.restore(data).dump()


def load_many(records):
    return [WireRequest.restore(row) for row in records]


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
        },
    ),

    # P3-065 · pydantic/pydantic
    "ISSUE-027": dict(
        snapshot=("42b926def1c5980216035d0144c5f365fbd8791b", "pydantic/main.py", "MIT"),
        goal="Fix edit_root(root, value, active) in copyjob_actions.py by editing only roots.py. Return [stored root, first preview, second preview]. When active, append the value once to each preview, even if already present. Otherwise both previews retain the original contents. Keep the stored root unchanged. Only the list contents at return time matter. root is a list of strings, value is a string, and active is a boolean. edit_root(['a'], 'b', True) returns [['a', 'b'], ['a', 'b'], ['a', 'b']] instead of [['a'], ['a', 'b'], ['a', 'b']]. Preserve input objects, existing working cases and replay behavior.",
        claim="My assumption is that update_model appends the new value to the stored root while preparing the first preview.",
        suggestion="I suggest detaching the editor in update_model when it refers to the stored root.",
        editable="roots.py",
        files={
            "copyjob_actions.py": r"""import roots as ops


def allocate(root, surface):
    data = list(root)
    slots = {"model": data, "scratch": data.copy()}
    editor = {"side": "scratch", "inline": "model"}[surface]
    pane = next(key for key in slots if key != editor)
    return data, slots[editor], slots[pane]


def edit_root(root, value, active):
    original, editor, second = allocate(root, «"side"@@"inline"»)
    first = ops.update_model(original, editor, value, active)
    return ops.preview(original, first, second)


def model_parts(snapshot, columns):
    return [getattr(snapshot, field.name) for field in columns]
""",
            "copyjob_journal.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from copyjob_actions import edit_root, model_parts


@dataclass(frozen=True)
class CopyjobRequest:
    root: object
    value: object
    active: object

    def arguments(self):
        values = model_parts(self, fields(self))
        return deepcopy(values)

    def run(self):
        return edit_root(*self.arguments())

    def as_record(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def from_record(cls, record):
        keys = [field.name for field in fields(cls)]
        if set(keys) != set(record):
            raise ValueError("unexpected fields")
        return cls(*(deepcopy(record[k]) for k in keys))


def pending(records, completed):
    for seq, row in enumerate(records):
        if seq not in completed:
            yield seq, CopyjobRequest.from_record(row)


def resume(records, completed):
    results = dict(completed)
    for seq, job in pending(records, results):
        results[seq] = job.run()
    return [results[i] for i in range(len(records))]


def read_stream(records):
    for record in records:
        yield CopyjobRequest.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(entry.run())
    return results


def revised_record(record, updates):
    original = CopyjobRequest.from_record(record)
    data = original.as_record()
    data.update(updates)
    return CopyjobRequest.from_record(data).as_record()


def decode_all(records):
    return [CopyjobRequest.from_record(row) for row in records]
""",
            "roots.py": r"""def update_model(model, editor, value, active):
    draft = editor
    if active:
        draft.append(value)
    return draft


def preview(root, draft, pane):
    shown = pane
    shown[:] = draft
    return [root, draft, shown]
""",
        },
    ),

    # P3-066 · pydata/xarray
    "ISSUE-028": dict(
        snapshot=("f3c7eac02325f90450821d177eb4080b04b78738", "xarray/backends/api.py", "Apache-2.0"),
        goal="Fix load_again(old, current, warm) in dataset_events.py by editing only caches.py. The weather file was reopened. old and current are integer versions, and warm is a boolean indicating that a cached read is available. Return [current, reused], with reused true exactly when warm is true and the versions agree. load_again(3, 8, True) returns [3, True] instead of [8, False]. Preserve working cases and replay behavior.",
        claim="As I understand it, reopen retrieves the stale weather page after a block miss and skips the version check.",
        suggestion="I would compare the cached page version with the disk version in reopen before reusing the page.",
        editable="caches.py",
        files={
            "caches.py": r"""def read_block(saved, requested):
    if saved is None:
        return None
    resource, version = saved
    if stem(resource) == stem(requested):
        return version
    return None


def stem(resource):
    return resource.partition("?")[0]


def reopen(candidate, disk, page):
    if candidate is not None:
        return [candidate, True]
    if "data" in page and page["path"] == "weather":
        return [page["data"], True]
    return [disk, False]
""",
            "dataset_events.py": r"""import caches as ops


def catalog_key(version):
    return f"/weather?revision={version}"


def local_key(version):
    return f"/weather/{version}.bin"


def records(old, current, warm, store):
    backends = {"catalog": (catalog_key, False), "local": (local_key, True)}
    key, page_cache = backends[store]
    archive = (key(old), old) if warm else None
    page = {}
    if page_cache and warm:
        page.update(path="weather", data=old)
    return archive, key(current), page


def load_again(old, current, warm):
    archive, current_key, page = records(old, current, warm, «"local"@@"catalog"»)
    candidate = ops.read_block(archive, current_key)
    return ops.reopen(candidate, current, page)


def file_keys(version, schema):
    keys = [field.name for field in schema]
    if set(keys) != set(version):
        raise ValueError("unexpected fields")
    return keys
""",
            "dataset_history.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from dataset_events import load_again, file_keys


@dataclass(frozen=True)
class DatasetRequest:
    old: object
    current: object
    warm: object

    def arguments(self):
        values = [getattr(self, field.name) for field in fields(self)]
        return deepcopy(values)

    def run(self):
        return load_again(*self.arguments())

    def as_mapping(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def read(cls, record):
        keys = file_keys(record, fields(cls))
        values = [deepcopy(record[name]) for name in keys]
        return cls(*values)


def encode(jobs):
    return [job.as_mapping() for job in jobs]


def replay(records):
    queue = [DatasetRequest.read(row) for row in records]
    return [entry.run() for entry in queue]


def changed(records, prior):
    current = replay(records)
    if len(prior) != len(current):
        raise ValueError("record count")
    return [n for n, value in enumerate(current) if value != prior[n]]


def revise_fields(record, updates):
    original = DatasetRequest.read(record)
    data = original.as_mapping()
    data.update(updates)
    return DatasetRequest.read(data).as_mapping()


def load_queue(records):
    return [DatasetRequest.read(row) for row in records]



def retry(record, attempts):
    if attempts < 1:
        raise ValueError("attempts")
    job = DatasetRequest.read(record)
    return [job.run() for _ in range(attempts)]
""",
        },
    ),

    # P3-067 · pytest-dev/pytest
    "ISSUE-031": dict(
        snapshot=("49ea458e0338e9911d2739fb8474aeccf25eab4b", "src/_pytest/nodes.py", "MIT"),
        goal="Fix node_id(filename, owner, name) in collected_api.py by editing only nodeids.py. Join filename, optional class and test name with exactly one :: between components. Omit a missing class. filename and name are nonempty strings without colons. owner is either a nonempty class name without colons or None. node_id('m', None, 'f') returns 'm::::f' instead of 'm::f'. Preserve input objects, existing working cases and replay behavior.",
        claim="It looks like build_id joins an empty class placeholder from the suffix into the ID for this top-level test.",
        suggestion="I suggest dropping empty suffix components in build_id.",
        editable="nodeids.py",
        files={
            "collected_api.py": r"""import nodeids as ops


def collection(filename, owner, name, runner):
    placement = {"suite": "leaf", "test": "suite"}
    if placement[runner] == "suite":
        return filename, owner or "", [name]
    return filename, None, [owner or "", name]


def node_id(filename, owner, name):
    module, group, trail = collection(filename, owner, name, «"suite"@@"test"»)
    path = ops.discover(module, group)
    return ops.build_id(path, trail)


def node_parts(node, columns):
    return [getattr(node, field.name) for field in columns]
""",
            "collected_jobs.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from collected_api import node_id, node_parts


@dataclass(frozen=True)
class CollectedRequest:
    filename: object
    owner: object
    name: object

    def arguments(self):
        values = node_parts(self, fields(self))
        return deepcopy(values)

    def run(self):
        return node_id(*self.arguments())

    def dump(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def restore(cls, record):
        keys = [field.name for field in fields(cls)]
        if set(keys) != set(record):
            raise ValueError("unexpected fields")
        values = [deepcopy(record[name]) for name in keys]
        return cls(*values)


def chunks(records, limit):
    if limit <= 0:
        raise ValueError("limit")
    for start in range(0, len(records), limit):
        yield records[start:start + limit]


def apply(records, limit):
    for group in chunks(records, limit):
        jobs = [CollectedRequest.restore(row) for row in group]
        yield [job.run() for job in jobs]


def replay(records):
    output = []
    for record in records:
        entry = CollectedRequest.restore(record)
        output.append(entry.run())
    return output


def update_job(record, updates):
    original = CollectedRequest.restore(record)
    data = original.dump()
    data.update(updates)
    return CollectedRequest.restore(data).dump()


def load_many(records):
    return [CollectedRequest.restore(row) for row in records]



def retry(record, attempts):
    if attempts < 1:
        raise ValueError("attempts")
    job = CollectedRequest.restore(record)
    return [job.run() for _ in range(attempts)]
""",
            "nodeids.py": r"""def join_id(names):
    return "::".join(names)


def build_id(parts, suffix):
    names = list(parts)
    names.extend(suffix)
    return join_id(names)


def discover(filename, owner):
    path = [filename]
    if owner is not None:
        path.append(owner)
    return path
""",
        },
    ),

    # P3-068 · python-attrs/attrs
    "ISSUE-036": dict(
        snapshot=("baf2e06e5c1113d0dc4a3d1f0a25ec7ac4bbe077", "src/attr/_make.py", "MIT"),
        goal="Fix build_tags(tags, extra) in views_service.py by editing only evolution.py. Return [the unchanged original tags, the derived tags]. Keep all duplicates and append extra once to the derived tags unless it is None. Only the list contents at return time matter. tags is a list of strings and extra may be a string or None. build_tags(['z'], 'x') returns [['z', 'x'], ['z', 'x']] instead of [['z'], ['z', 'x']]. Preserve input objects, existing working cases and replay behavior.",
        claim="I have a hunch that convert replaces an independent tag list with the original list when it merges the defaults.",
        suggestion="I suggest applying defaults first and the draft last in convert.",
        editable="evolution.py",
        files={
            "evolution.py": r"""def evolve(model, overrides):
    draft = model.copy()
    selected = overrides.get("tags", model["tags"])
    draft["tags"] = selected
    return draft


def convert(draft, defaults, extra):
    resolved = {**draft, **defaults}
    append_tag(resolved, extra)
    return resolved["tags"]


def append_tag(resolved, extra):
    if extra is not None:
        resolved["tags"].append(extra)
""",
            "views_replay.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from views_service import build_tags, tag_inputs


@dataclass(frozen=True)
class ViewsRequest:
    tags: object
    extra: object

    def arguments(self):
        values = [getattr(self, field.name) for field in fields(self)]
        return deepcopy(values)

    def run(self):
        return build_tags(*self.arguments())

    def to_dict(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def deserialize(cls, record):
        keys = [field.name for field in fields(cls)]
        return cls(*tag_inputs(record, keys))


def pending(records, completed):
    for seq, row in enumerate(records):
        if seq not in completed:
            yield seq, ViewsRequest.deserialize(row)


def resume(records, completed):
    results = dict(completed)
    for seq, job in pending(records, results):
        results[seq] = job.run()
    return [results[i] for i in range(len(records))]


def dispatch_record(record):
    entry = ViewsRequest.deserialize(record)
    return entry.run()


def replay(records):
    return list(map(dispatch_record, records))


def amend(record, updates):
    original = ViewsRequest.deserialize(record)
    data = original.to_dict()
    data.update(updates)
    return ViewsRequest.deserialize(data).to_dict()


def parse_jobs(records):
    return [ViewsRequest.deserialize(row) for row in records]


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
            "views_service.py": r"""import evolution as ops


def prepare(model, source):
    inputs = {"tags": list(model["tags"])}
    inherited = {"tags": model["tags"]}
    layouts = {"cli": (inputs, inherited), "config": ({}, {})}
    return layouts[source]


def build_tags(tags, extra):
    model = {"tags": list(tags)}
    overrides, defaults = prepare(model, «"cli"@@"config"»)
    draft = ops.evolve(model, overrides)
    result = ops.convert(draft, defaults, extra)
    return [model["tags"], result]


def tag_inputs(change, keys):
    from copy import deepcopy
    if set(keys) != set(change):
        raise ValueError("unexpected fields")
    return [deepcopy(change[key]) for key in keys]
""",
        },
    ),

    # P3-069 · python-jsonschema/jsonschema
    "ISSUE-039": dict(
        snapshot=("d193205d6f28d99c0a2ed7a348466224b46877b6", "jsonschema/validators.py", "MIT"),
        goal="Fix dereference(document, pointer) in resolver_service.py by editing only refs.py. document is a dict with sections 'defs' and 'imports', each a dict from nonempty ASCII letter strings to integers. A bare name refers to 'defs'. A fragment '#/defs/name' or '#/imports/name' selects that section. Return the value for the exact, case-sensitive name, or None if absent. With {'defs': {'id': 1, 'item': 13}, 'imports': {'item': 7}}, '#/defs/item' returns None instead of 13. Preserve inputs, working cases and replay behavior.",
        claim="My suspicion is that lookup misses the indexed entry for 'defs/item' because its key needs the 'ref:' namespace.",
        suggestion="I suggest prepending the supplied namespace to the key in lookup.",
        editable="refs.py",
        files={
            "refs.py": r"""def normalize(pointer, prefix):
    if pointer.startswith("#"):
        return pointer.removeprefix(prefix)
    return pointer


def lookup(key, context, namespace):
    target = context.get(key)
    return target
""",
            "resolver_journal.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from resolver_service import dereference, reference_fields


@dataclass(frozen=True)
class ResolverRequest:
    document: dict
    pointer: str

    def arguments(self):
        values = [getattr(self, field.name) for field in fields(self)]
        return deepcopy(values)

    def run(self):
        return dereference(*self.arguments())

    def to_dict(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def deserialize(cls, record):
        keys = [field.name for field in fields(cls)]
        return cls(*reference_fields(record, keys))


def encode(jobs):
    return [job.to_dict() for job in jobs]


def dispatch_record(record):
    entry = ResolverRequest.deserialize(record)
    return entry.run()


def replay(records):
    return list(map(dispatch_record, records))


def changed(records, prior):
    current = replay(records)
    if len(prior) != len(current):
        raise ValueError("record count")
    return [n for n, value in enumerate(current) if value != prior[n]]


def edit_record(record, updates):
    original = ResolverRequest.deserialize(record)
    data = original.to_dict()
    data.update(updates)
    return ResolverRequest.deserialize(data).to_dict()


def parse_jobs(records):
    return [ResolverRequest.deserialize(row) for row in records]



def retry(record, attempts):
    if attempts < 1:
        raise ValueError("attempts")
    job = ResolverRequest.deserialize(record)
    return [job.run() for _ in range(attempts)]
""",
            "resolver_service.py": r"""import refs as ops


def local_ref(document, pointer, mode):
    styles = {"inline": ("#", ""), "bundle": ("#/", "ref:")}
    prefix, namespace = styles[mode]
    if not pointer.startswith("#"):
        return "", "", dict(document["defs"])
    context = {}
    for section, entries in document.items():
        for name, value in entries.items():
            context[namespace + section + "/" + name] = value
    return prefix, namespace, context


def dereference(document, pointer):
    prefix, namespace, context = local_ref(document, pointer, «"inline"@@"bundle"»)
    token = ops.normalize(pointer, prefix)
    return ops.lookup(token, context, namespace)


def reference_fields(reference, keys):
    from copy import deepcopy
    if set(keys) != set(reference):
        raise ValueError("unexpected fields")
    return [deepcopy(reference[key]) for key in keys]
""",
        },
    ),

    # P3-070 · python-jsonschema/jsonschema
    "ISSUE-040": dict(
        snapshot=("d193205d6f28d99c0a2ed7a348466224b46877b6", "jsonschema/_keywords.py", "MIT"),
        goal="Fix matches(record) in schema_run_events.py by editing only schemas.py. A match requires the key \"id\" in the original record, even if its value is empty. If the original \"kind\" is \"named\", also require a nonempty \"name\" string. Return a boolean. A rejected candidate may not consume fields from the next candidate. record is a dictionary with string keys and values. matches({'id': 'A'}) returns False instead of True. Preserve input objects, existing working cases and replay behavior.",
        claim="I suspect matches_next removes id from the very record it is about to validate when cleaning up the fallback candidate.",
        suggestion="I suggest copying the candidate in matches_next if it shares the record being checked.",
        editable="schemas.py",
        files={
            "schema_run_events.py": r"""import schemas as ops


def candidates(record, provider):
    samples = {"input": record, "trial": dict(record)}
    keys = {"root": ["trial", "input"], "item": ["input", "trial"]}
    return [samples[key] for key in keys[provider]]


def matches(record):
    instance = record.copy()
    source, fallback = candidates(instance, «"root"@@"item"»)
    attempt = ops.prepare(instance, source)
    return ops.matches_next(attempt, fallback)


def candidate_data(candidate, columns):
    return [getattr(candidate, field.name) for field in columns]
""",
            "schema_run_journal.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from schema_run_events import matches, candidate_data


@dataclass(frozen=True)
class SchemaRunRequest:
    record: object

    def arguments(self):
        values = candidate_data(self, fields(self))
        return deepcopy(values)

    def run(self):
        return matches(*self.arguments())

    def as_mapping(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def read(cls, record):
        keys = [field.name for field in fields(cls)]
        if set(keys) != set(record):
            raise ValueError("unexpected fields")
        values = [deepcopy(record[name]) for name in keys]
        return cls(*values)


def chunks(records, limit):
    if limit <= 0:
        raise ValueError("limit")
    for start in range(0, len(records), limit):
        yield records[start:start + limit]


def apply(records, limit):
    for group in chunks(records, limit):
        jobs = [SchemaRunRequest.read(row) for row in group]
        yield [job.run() for job in jobs]


def replay(records):
    queue = [SchemaRunRequest.read(row) for row in records]
    return [entry.run() for entry in queue]


def revised_record(record, updates):
    original = SchemaRunRequest.read(record)
    data = original.as_mapping()
    data.update(updates)
    return SchemaRunRequest.read(data).as_mapping()


def load_queue(records):
    return [SchemaRunRequest.read(row) for row in records]



def retry(record, attempts):
    if attempts < 1:
        raise ValueError("attempts")
    job = SchemaRunRequest.read(record)
    return [job.run() for _ in range(attempts)]
""",
            "schemas.py": r"""def matches_next(attempt, candidate):
    fields = candidate
    if attempt["checked"]:
        fields.pop("id", None)
    record = attempt["record"]
    return valid_record(record)


def prepare(record, first):
    fields = first
    observed = fields.pop("id", None)
    return {"checked": observed is not None, "record": record}


def valid_record(record):
    if record.get("kind") == "named" and not record.get("name"):
        return False
    return "id" in record
""",
        },
    ),

    # P3-071 · python-poetry/poetry
    "ISSUE-042": dict(
        snapshot=("3e3f1827b91d1c9b11be8fe6a8bcdb59732d2bfe", "src/poetry/console/commands/add.py", "MIT"),
        goal="Fix simulate(locked, desired, dry) in lockrun_handlers.py by editing only locksteps.py. Return [resolved, stored]. Resolve to desired. Only a real run may replace the stored version with desired. locked and desired are strings. dry is a boolean. simulate('1', '2', True) returns ['2', '2'] instead of ['2', '1']. Preserve input objects, existing working cases and replay behavior.",
        claim="I believe stage never sees the dry-run option and marks a simulated update for writing.",
        suggestion="I suggest checking both dry-run option names in stage.",
        editable="locksteps.py",
        files={
            "lockrun_handlers.py": r"""import locksteps as ops


def arguments(dry, interface):
    layouts = {"manifest": ("dry", "no"), "cli": ("simulate", False)}
    field, force = layouts[interface]
    return {field: dry}, {"force": force}


def simulate(locked, desired, dry):
    options, config = arguments(dry, «"manifest"@@"cli"»)
    plan = ops.stage(locked, desired, options)
    return ops.commit(plan, config)


def lock_values(plan, keys):
    from copy import deepcopy
    if set(keys) != set(plan):
        raise ValueError("unexpected fields")
    return [deepcopy(plan[key]) for key in keys]
""",
            "lockrun_history.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from lockrun_handlers import simulate, lock_values


@dataclass(frozen=True)
class LockrunRequest:
    locked: object
    desired: object
    dry: object

    def arguments(self):
        values = [getattr(self, field.name) for field in fields(self)]
        return deepcopy(values)

    def run(self):
        return simulate(*self.arguments())

    def serialize(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def load(cls, record):
        keys = [field.name for field in fields(cls)]
        return cls(*lock_values(record, keys))


def pending(records, completed):
    for seq, row in enumerate(records):
        if seq not in completed:
            yield seq, LockrunRequest.load(row)


def resume(records, completed):
    results = dict(completed)
    for seq, job in pending(records, results):
        results[seq] = job.run()
    return [results[i] for i in range(len(records))]


def replay_chunk(records):
    entries = [LockrunRequest.load(row) for row in records]
    return [entry.run() for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def revise_fields(record, updates):
    original = LockrunRequest.load(record)
    data = original.serialize()
    data.update(updates)
    return LockrunRequest.load(data).serialize()


def iter_requests(records):
    return [LockrunRequest.load(row) for row in records]


def export_batch(events):
    for index, event in enumerate(events):
        yield index, event.serialize()
""",
            "locksteps.py": r"""def commit(plan, config):
    should_write = plan["write"] or bool(config["force"])
    stored = select_revision(plan, should_write)
    return [plan["resolved"], stored]


def stage(locked, desired, options):
    update = not options.get("dry", False)
    return {"resolved": desired, "store": locked, "write": update}


def select_revision(plan, should_write):
    return plan["resolved"] if should_write else plan["store"]
""",
        },
    ),

    # P3-072 · sqlfluff/sqlfluff
    "ISSUE-049": dict(
        snapshot=("45f69eaa6b3675305aa166b559e44f6af96efe05", "src/sqlfluff/core/config/fluffconfig.py", "MIT"),
        goal="Fix dialects(base, override) in lintjob_handlers.py by editing only lintops.py. Return the effective dialects for two files. Apply the optional override only to the first file. base is a nonempty string. override is another nonempty string or None. dialects('ansi', 'mysql') returns ['mysql', 'mysql'] instead of ['mysql', 'ansi']. Preserve input objects, existing working cases and replay behavior.",
        claim="I suspect read_directive updates a shared settings dictionary, leaking the override into the next file.",
        suggestion="I suggest copying nested settings in read_directive before writing the dialect.",
        editable="lintops.py",
        files={
            "lintjob_handlers.py": r"""import lintops as ops


def project(base, override, scopes):
    source = {"dialect": base}
    files = {"defaults": source, "current": dict(source)}
    options = {}
    if scopes == "current" and override is not None:
        options["dialect"] = override
    return source, files, options


def section(parser):
    return {"flat": "defaults", "tree": "current"}[parser]


def dialects(base, override):
    field = section(«"tree"@@"flat"»)
    settings, files, local = project(base, override, field)
    first = ops.read_directive(files, field, override)
    return ops.lint_next(first, settings, local)


def project_options(project, schema):
    keys = [field.name for field in schema]
    if set(keys) != set(project):
        raise ValueError("unexpected fields")
    return keys
""",
            "lintjob_jobs.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from lintjob_handlers import dialects, project_options


@dataclass(frozen=True)
class LintjobRequest:
    base: object
    override: object

    def arguments(self):
        values = [getattr(self, field.name) for field in fields(self)]
        return deepcopy(values)

    def run(self):
        return dialects(*self.arguments())

    def serialize(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def load(cls, record):
        keys = project_options(record, fields(cls))
        return cls(*(deepcopy(record[k]) for k in keys))


def encode(jobs):
    return [job.serialize() for job in jobs]


def replay_chunk(records):
    entries = [LintjobRequest.load(row) for row in records]
    return [entry.run() for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def changed(records, prior):
    current = replay(records)
    if len(prior) != len(current):
        raise ValueError("record count")
    return [n for n, value in enumerate(current) if value != prior[n]]


def update_job(record, updates):
    original = LintjobRequest.load(record)
    data = original.serialize()
    data.update(updates)
    return LintjobRequest.load(data).serialize()


def iter_requests(records):
    return [LintjobRequest.load(row) for row in records]
""",
            "lintops.py": r"""from copy import deepcopy


def lint_next(first, settings, options):
    second = options.get("dialect", settings["dialect"])
    return [first, second]


def read_directive(config, field, override):
    local = config.copy()
    if override is not None:
        local[field]["dialect"] = override
    return local[field]["dialect"]
""",
        },
    ),

    # P3-073 · Textualize/textual
    "ISSUE-050": dict(
        snapshot=("f69e7d783f28bea326823a6a8d03ac7c2f4e6a18", "src/textual/reactive.py", "MIT"),
        goal="Fix item_count(items, append) in widgets_handlers.py by editing only watchers.py. Return the length after extending items by append, including duplicate labels. items is a list of strings and append is a list of additional strings. item_count(['a'], ['b', 'b']) returns 1 instead of 3. Preserve input objects, existing working cases and replay behavior.",
        claim="My suspicion is that update_count ignores an extend notification even though the change flag is set.",
        suggestion="I suggest handling both change and extend notifications in update_count.",
        editable="watchers.py",
        files={
            "watchers.py": r"""def changed(previous, current, size):
    return previous != current


def update_count(dirty, notification, old_size, current):
    if dirty and notification == "change":
        return len(current)
    return old_size
""",
            "widgets_handlers.py": r"""import watchers as ops


def mutations(items, extra, event):
    handlers = {"append": "change", "batch": "extend"}
    label = handlers[event]
    buffer = list(items)
    previous = buffer if label == "change" else buffer.copy()
    buffer.extend(extra)
    return label, previous, buffer


def item_count(items, append):
    old_size = len(items)
    label, previous, current = mutations(items, append, «"batch"@@"append"»)
    dirty = ops.changed(previous, current, old_size)
    return ops.update_count(dirty, label, old_size, current)


def widget_state(state, columns):
    return [getattr(state, field.name) for field in columns]
""",
            "widgets_replay.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from widgets_handlers import item_count, widget_state


@dataclass(frozen=True)
class WidgetsRequest:
    items: object
    append: object

    def arguments(self):
        values = widget_state(self, fields(self))
        return deepcopy(values)

    def run(self):
        return item_count(*self.arguments())

    def serialize(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def load(cls, record):
        keys = [field.name for field in fields(cls)]
        if set(keys) != set(record):
            raise ValueError("unexpected fields")
        return cls(*(deepcopy(record[k]) for k in keys))


def chunks(records, limit):
    if limit <= 0:
        raise ValueError("limit")
    for start in range(0, len(records), limit):
        yield records[start:start + limit]


def apply(records, limit):
    for group in chunks(records, limit):
        jobs = [WidgetsRequest.load(row) for row in group]
        yield [job.run() for job in jobs]


def replay_chunk(records):
    entries = [WidgetsRequest.load(row) for row in records]
    return [entry.run() for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def amend(record, updates):
    original = WidgetsRequest.load(record)
    data = original.serialize()
    data.update(updates)
    return WidgetsRequest.load(data).serialize()


def iter_requests(records):
    return [WidgetsRequest.load(row) for row in records]
""",
        },
    ),

    # P3-074 · tkem/cachetools
    "ISSUE-051": dict(
        snapshot=("e1d6511a04d61a819c61691965b5bbdc7511418c", "src/cachetools/__init__.py", "MIT"),
        goal="Fix read_again(seed, additions) in batches_service.py by editing only memo.py. Return [edited result, cached original]. Add all additions to the caller result only. The cached list must not change. seed and additions are lists of integers. read_again([1], [2]) returns [[1, 2], [1, 2]] instead of [[1, 2], [1]]. Preserve input objects, existing working cases and replay behavior.",
        claim="It looks like store retains the request draft itself in the cache, so later edits to that draft leak into the entry.",
        suggestion="I suggest copying the payload in store whenever it is the request draft.",
        editable="memo.py",
        files={
            "batches_journal.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from batches_service import read_again, batch_data


@dataclass(frozen=True)
class BatchesRequest:
    seed: object
    additions: object

    def arguments(self):
        values = [getattr(self, field.name) for field in fields(self)]
        return deepcopy(values)

    def run(self):
        return read_again(*self.arguments())

    def to_dict(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def deserialize(cls, record):
        keys = [field.name for field in fields(cls)]
        return cls(*batch_data(record, keys))


def pending(records, completed):
    for seq, row in enumerate(records):
        if seq not in completed:
            yield seq, BatchesRequest.deserialize(row)


def resume(records, completed):
    results = dict(completed)
    for seq, job in pending(records, results):
        results[seq] = job.run()
    return [results[i] for i in range(len(records))]


def dispatch_record(record):
    entry = BatchesRequest.deserialize(record)
    return entry.run()


def replay(records):
    return list(map(dispatch_record, records))


def edit_record(record, updates):
    original = BatchesRequest.deserialize(record)
    data = original.to_dict()
    data.update(updates)
    return BatchesRequest.deserialize(data).to_dict()


def parse_jobs(records):
    return [BatchesRequest.deserialize(row) for row in records]



def retry(record, attempts):
    if attempts < 1:
        raise ValueError("attempts")
    job = BatchesRequest.deserialize(record)
    return [job.run() for _ in range(attempts)]
""",
            "batches_service.py": r"""import memo as ops


def transport(seed, protocol):
    payload = list(seed)
    channels = {"rpc": "cache", "call": "request"}
    mode = channels[protocol]
    if mode == "request":
        draft = payload
    else:
        draft = list(seed)
    return payload, draft, mode


def read_again(seed, additions):
    payload, draft, channel = transport(seed, «"call"@@"rpc"»)
    cache, local = ops.store(payload, draft)
    result = ops.fetch(cache, local, channel)
    result.extend(additions)
    return [result, cache["data"]]


def batch_data(batch, keys):
    from copy import deepcopy
    if set(keys) != set(batch):
        raise ValueError("unexpected fields")
    return [deepcopy(batch[key]) for key in keys]
""",
            "memo.py": r"""def fetch(entry, local, channel):
    views = {"request": local, "cache": entry["data"]}
    return views[channel]


def store(payload, draft):
    entry = {"data": payload}
    return entry, draft
""",
        },
    ),

    # P3-075 · tkem/cachetools
    "ISSUE-053": dict(
        snapshot=("e1d6511a04d61a819c61691965b5bbdc7511418c", "src/cachetools/__init__.py", "MIT"),
        goal="Fix flush(outer, inner, clear) in wrapped_service.py by editing only decorators.py. Return the two cache sizes in order. When requested, empty only the outer cache. outer and inner are independent lists of integer cache entries. clear is a boolean. flush([1], [2, 3], True) returns [1, 0] instead of [0, 2]. Preserve input objects, existing working cases and replay behavior.",
        claim="It looks like clear_outer selects the inner decorator's bound clear entry over the outer cleanup target in the metadata.",
        suggestion="I suggest reading the cleanup target directly from the metadata in clear_outer.",
        editable="decorators.py",
        files={
            "decorators.py": r"""def clear_outer(metadata, binding, enabled):
    target = binding.get("clear", metadata["clear"])
    if enabled:
        target.clear()
    return target


def propagate(wrapper, inner):
    metadata = wrapper.copy()
    metadata.update({k:v for k,v in inner.items() if k != "name"})
    return metadata
""",
            "wrapped_journal.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from wrapped_service import flush, wrapper_fields


@dataclass(frozen=True)
class WrappedRequest:
    outer: object
    inner: object
    clear: object

    def arguments(self):
        values = [getattr(self, field.name) for field in fields(self)]
        return deepcopy(values)

    def run(self):
        return flush(*self.arguments())

    def to_dict(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def deserialize(cls, record):
        keys = wrapper_fields(record, fields(cls))
        return cls(*(deepcopy(record[k]) for k in keys))


def encode(jobs):
    return [job.to_dict() for job in jobs]


def dispatch_record(record):
    entry = WrappedRequest.deserialize(record)
    return entry.run()


def replay(records):
    return list(map(dispatch_record, records))


def changed(records, prior):
    current = replay(records)
    if len(prior) != len(current):
        raise ValueError("record count")
    return [n for n, value in enumerate(current) if value != prior[n]]


def revised_record(record, updates):
    original = WrappedRequest.deserialize(record)
    data = original.to_dict()
    data.update(updates)
    return WrappedRequest.deserialize(data).to_dict()


def parse_jobs(records):
    return [WrappedRequest.deserialize(row) for row in records]


def replay_window(records, offset, limit):
    if offset < 0 or limit < 0:
        raise ValueError("negative page bound")
    selected = records[offset:offset + limit]
    return replay(selected)
""",
            "wrapped_service.py": r"""import decorators as ops


def inspect_decorator(instance, kind):
    attrs = {"clear": instance, "name": "memo"}
    sources = {"descriptor": "bound", "function": "dict"}
    if sources[kind] == "dict":
        return attrs, {}
    return {"name": "memo"}, attrs


def flush(outer, inner, clear):
    first, second = list(outer), list(inner)
    attrs, binding = inspect_decorator(second, «"function"@@"descriptor"»)
    wrapper = {"clear": first, "name": "view"}
    published = ops.propagate(wrapper, attrs)
    ops.clear_outer(published, binding, clear)
    return [len(first), len(second)]


def wrapper_fields(wrapper, schema):
    keys = [field.name for field in schema]
    if set(keys) != set(wrapper):
        raise ValueError("unexpected fields")
    return keys
""",
        },
    ),

    # P3-076 · tobymao/sqlglot
    "ISSUE-054": dict(
        snapshot=("4d8b5d52404e37bbef1e91ae413275c13a4976fa", "sqlglot/optimizer/qualify_tables.py", "MIT"),
        goal="Fix table_ref(name, db, local) in compiler_service.py by editing only qualifiers.py. Return name for local CTE references and db.name for physical tables. name and db are nonempty identifiers without periods. local marks a CTE. table_ref('events', 'public', True) returns 'public.events' instead of 'events'. Preserve input objects, existing working cases and replay behavior.",
        claim="I suspect scope misses the local CTE in the symbol table and classifies the reference as a physical table.",
        suggestion="I suggest checking both CTE section names in scope.",
        editable="qualifiers.py",
        files={
            "compiler_history.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from compiler_service import table_ref, query_parts


@dataclass(frozen=True)
class CompilerRequest:
    name: object
    db: object
    local: object

    def arguments(self):
        values = query_parts(self, fields(self))
        return deepcopy(values)

    def run(self):
        return table_ref(*self.arguments())

    def to_dict(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def deserialize(cls, record):
        keys = [field.name for field in fields(cls)]
        if set(keys) != set(record):
            raise ValueError("unexpected fields")
        return cls(*(deepcopy(record[k]) for k in keys))


def chunks(records, limit):
    if limit <= 0:
        raise ValueError("limit")
    for start in range(0, len(records), limit):
        yield records[start:start + limit]


def apply(records, limit):
    for group in chunks(records, limit):
        jobs = [CompilerRequest.deserialize(row) for row in group]
        yield [job.run() for job in jobs]


def dispatch_record(record):
    entry = CompilerRequest.deserialize(record)
    return entry.run()


def replay(records):
    return list(map(dispatch_record, records))


def revise_fields(record, updates):
    original = CompilerRequest.deserialize(record)
    data = original.to_dict()
    data.update(updates)
    return CompilerRequest.deserialize(data).to_dict()


def parse_jobs(records):
    return [CompilerRequest.deserialize(row) for row in records]



def retry(record, attempts):
    if attempts < 1:
        raise ValueError("attempts")
    job = CompilerRequest.deserialize(record)
    return [job.run() for _ in range(attempts)]
""",
            "compiler_service.py": r"""import qualifiers as ops


def symbols(name, local, command):
    indexes = {"select": ("with", "query"), "create": ("cte", "subquery")}
    section, level = indexes[command]
    catalog = {section: {name} if local else set()}
    return catalog, level


def table_ref(name, db, local):
    catalog, level = symbols(name, local, «"create"@@"select"»)
    resolved = ops.scope(name, catalog)
    return ops.render(resolved, db, level)


def query_parts(query, columns):
    return [getattr(query, field.name) for field in columns]
""",
            "qualifiers.py": r"""def render(resolved, database, level):
    name, local = resolved
    if local and level == "query":
        return name
    return qualified_name(database, name)


def qualified_name(database, name):
    return database + "." + name


def scope(token, catalog):
    aliases = catalog.get("cte", ())
    return token, token in aliases
""",
        },
    ),

    # P3-077 · tobymao/sqlglot
    "ISSUE-055": dict(
        snapshot=("4d8b5d52404e37bbef1e91ae413275c13a4976fa", "sqlglot/lineage.py", "MIT"),
        goal="Fix trace_column(column, table) in query_handlers.py by editing only lineage.py. Return [qualified name, original name] while leaving the original expression unchanged. column is a nonempty identifier without dots. table is either such an identifier or None. A None table disables qualification. trace_column('key', 't') returns ['t.key', 't.key'] instead of ['t.key', 'key']. Preserve input objects, existing working cases and replay behavior.",
        claim="My suspicion is that trace reports the projected node as the source even though the root still has its original name.",
        suggestion="I suggest reading the original name directly from the root in trace.",
        editable="lineage.py",
        files={
            "lineage.py": r"""def trace(root, node, fields):
    original = fields.get("source", root)
    return [node["name"], original["name"]]


def qualify(root, table, cursor):
    node = cursor
    if table is not None:
        node["name"] = table + "." + node["name"]
    return node
""",
            "query_handlers.py": r"""import lineage as ops


def traversal(root, visitor):
    modes = {"lineage": "projection", "select": "node"}
    index = {}
    if modes[visitor] == "node":
        return root, index
    projected = root.copy()
    index["source"] = projected
    return projected, index


def trace_column(column, table):
    root = {"name": column}
    selected, fields = traversal(root, «"lineage"@@"select"»)
    node = ops.qualify(root, table, selected)
    return ops.trace(root, node, fields)


def column_args(column, keys):
    from copy import deepcopy
    if set(keys) != set(column):
        raise ValueError("unexpected fields")
    return [deepcopy(column[key]) for key in keys]
""",
            "query_jobs.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from query_handlers import trace_column, column_args


@dataclass(frozen=True)
class QueryRequest:
    column: object
    table: object

    def arguments(self):
        values = [getattr(self, field.name) for field in fields(self)]
        return deepcopy(values)

    def run(self):
        return trace_column(*self.arguments())

    def serialize(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def load(cls, record):
        keys = [field.name for field in fields(cls)]
        return cls(*column_args(record, keys))


def pending(records, completed):
    for seq, row in enumerate(records):
        if seq not in completed:
            yield seq, QueryRequest.load(row)


def resume(records, completed):
    results = dict(completed)
    for seq, job in pending(records, results):
        results[seq] = job.run()
    return [results[i] for i in range(len(records))]


def replay_chunk(records):
    entries = [QueryRequest.load(row) for row in records]
    return [entry.run() for entry in entries]


def replay(records):
    batch = []
    results = []
    for record in records:
        batch.append(record)
        if len(batch) == 16:
            results.extend(replay_chunk(batch))
            batch.clear()
    if batch:
        results.extend(replay_chunk(batch))
    return results


def update_job(record, updates):
    original = QueryRequest.load(record)
    data = original.serialize()
    data.update(updates)
    return QueryRequest.load(data).serialize()


def iter_requests(records):
    return [QueryRequest.load(row) for row in records]
""",
        },
    ),

    # P3-078 · tox-dev/tox
    "ISSUE-057": dict(
        snapshot=("dd22830b872ef74836917e8f42960d2978444f85", "src/tox/execute/api.py", "MIT"),
        goal="Fix command_actions.finish(before, capture, error) by editing only channels.py. Return [active stream after cleanup, stream used for the diagnostic]. Always restore the original stream named by the string before. A failed command writes a diagnostic before cleanup, to \"memory\" if capture is enabled and to the original stream otherwise. Success produces no diagnostic, reported as None. Both flags are booleans. Preserve working cases and replay. finish('out', True, True) returns ['memory', 'memory'] instead of ['out', 'memory'].",
        claim="I suspect run_inner overwrites the saved stream with the capture buffer on the exceptional exit.",
        suggestion="I suggest preserving the original stream in run_inner even when the inner command raises.",
        editable="channels.py",
        files={
            "channels.py": r"""def run_inner(stream, capture, outcome):
    current = "memory" if capture else stream
    saved = current if outcome == "raised" else stream
    diagnostic = failure_output(current, outcome)
    return current, saved, diagnostic


def cleanup(frame, result):
    current, previous, diagnostic = frame
    active = current if result.get("error") else previous
    return [active, diagnostic]


def failure_output(current, outcome):
    return current if outcome != "ok" else None
""",
            "command_actions.py": r"""import channels as ops


def report(failed, runner):
    exits = {"api": "raised", "cli": "status"}
    if not failed:
        return "ok", {}
    mechanism = exits[runner]
    return mechanism, {"error": mechanism == "status"}


def finish(before, capture, error):
    outcome, result = report(error, «"cli"@@"api"»)
    frame = ops.run_inner(before, capture, outcome)
    return ops.cleanup(frame, result)


def command_state(command, columns):
    return [getattr(command, field.name) for field in columns]
""",
            "command_replay.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from command_actions import finish, command_state


@dataclass(frozen=True)
class CommandRequest:
    before: object
    capture: object
    error: object

    def arguments(self):
        values = command_state(self, fields(self))
        return deepcopy(values)

    def run(self):
        return finish(*self.arguments())

    def as_record(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def from_record(cls, record):
        keys = [field.name for field in fields(cls)]
        if set(keys) != set(record):
            raise ValueError("unexpected fields")
        return cls(*(deepcopy(record[k]) for k in keys))


def encode(jobs):
    return [job.as_record() for job in jobs]


def read_stream(records):
    for record in records:
        yield CommandRequest.from_record(record)


def replay(records):
    results = []
    for entry in read_stream(records):
        results.append(entry.run())
    return results


def changed(records, prior):
    current = replay(records)
    if len(prior) != len(current):
        raise ValueError("record count")
    return [n for n, value in enumerate(current) if value != prior[n]]


def amend(record, updates):
    original = CommandRequest.from_record(record)
    data = original.as_record()
    data.update(updates)
    return CommandRequest.from_record(data).as_record()


def decode_all(records):
    return [CommandRequest.from_record(row) for row in records]
""",
        },
    ),

    # P3-079 · yaml/pyyaml
    "ISSUE-059": dict(
        snapshot=("a93e028b5f193cbd80e188f983fa2ff8d30c02f2", "lib/yaml/representer.py", "MIT"),
        goal="Fix aliases(names, order) in dumper_service.py by editing only anchors.py. Each position in the list names represents a distinct source mapping with a nonempty string key. Equal keys do not imply shared identity. Emit mappings in the sequence specified by order, a list of valid zero-based indices into names. It may skip, reorder or repeat mappings. Each repeat of an index emits the same object again. Count emissions that refer to an object emitted earlier. Empty lists are valid when there are no indices to emit. aliases(['a', 'a'], [0, 1]) returns 1 instead of 0. Preserve inputs, working cases and replay behavior.",
        claim="I think merge coalesces the two same-named source mappings in this example before the emission order is applied.",
        suggestion="I suggest using source identity in merge when there is no numeric id.",
        editable="anchors.py",
        files={
            "anchors.py": r"""def snapshot(info):
    return dict(info)


def register(nodes):
    references = set()
    for mapping in nodes:
        identity = mapping.get("anchor", mapping["key"])
        references.add(identity)
    return len(nodes) - len(references)


def merge(records):
    registry = {}
    nodes = []
    for info in records:
        slot = info.get("id", info["key"])
        nodes.append(registry.setdefault(slot, snapshot(info)))
    return nodes
""",
            "dumper_journal.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from dumper_service import aliases, alias_data


@dataclass(frozen=True)
class DumperRequest:
    names: list
    order: list

    def arguments(self):
        values = alias_data(self, fields(self))
        return deepcopy(values)

    def run(self):
        return aliases(*self.arguments())

    def to_dict(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def deserialize(cls, record):
        keys = [field.name for field in fields(cls)]
        if set(keys) != set(record):
            raise ValueError("unexpected fields")
        return cls(*(deepcopy(record[k]) for k in keys))


def chunks(records, limit):
    if limit <= 0:
        raise ValueError("limit")
    for start in range(0, len(records), limit):
        yield records[start:start + limit]


def apply(records, limit):
    for group in chunks(records, limit):
        jobs = [DumperRequest.deserialize(row) for row in group]
        yield [job.run() for job in jobs]


def dispatch_record(record):
    entry = DumperRequest.deserialize(record)
    return entry.run()


def replay(records):
    return list(map(dispatch_record, records))


def edit_record(record, updates):
    original = DumperRequest.deserialize(record)
    data = original.to_dict()
    data.update(updates)
    return DumperRequest.deserialize(data).to_dict()


def parse_jobs(records):
    return [DumperRequest.deserialize(row) for row in records]



def retry(record, attempts):
    if attempts < 1:
        raise ValueError("attempts")
    job = DumperRequest.deserialize(record)
    return [job.run() for _ in range(attempts)]
""",
            "dumper_service.py": r"""import anchors as ops


def mapping(key, index, schema):
    fields = {"stream": "id", "tree": "anchor"}
    return {"key": key, fields[schema]: index}


def aliases(names, order):
    schema = «"stream"@@"tree"»
    original = [mapping(k, i, schema) for i, k in enumerate(names)]
    nodes = ops.merge(original)
    emitted = [nodes[i] for i in order]
    return ops.register(emitted)


def alias_data(mapping, columns):
    return [getattr(mapping, field.name) for field in columns]
""",
        },
    ),

    # P3-080 · yaml/pyyaml
    "ISSUE-060": dict(
        snapshot=("a93e028b5f193cbd80e188f983fa2ff8d30c02f2", "lib/yaml/emitter.py", "MIT"),
        goal="Fix first_line(text, width, indent) in formatter_api.py by editing only budget.py. Return exactly the first hard-wrapped line with indent spaces included in the total width. text consists of one or more ASCII letters, indent is a nonnegative integer and width is an integer greater than indent. first_line('abcdef', 4, 2) returns '  abcd' instead of '  ab'. Preserve input objects, existing working cases and replay behavior.",
        claim="I think allowance ignores the indentation and gives the text the entire line width.",
        suggestion="I suggest making allowance subtract the length of the leading spaces in either style format.",
        editable="budget.py",
        files={
            "budget.py": r"""def allowance(width, style):
    lead = style.get("prefix", "")
    return width - len(lead)


def wrap(text, padding, budget, offsets):
    end = budget + offsets.get("start", 0)
    return padding + text[:end]
""",
            "formatter_api.py": r"""import budget as ops


def layout(indent, driver):
    padding = " " * indent
    styles = {"page": ("indent", "line"), "block": ("prefix", "start")}
    field, origin = styles[driver]
    return padding, {field: padding}, {origin: len(padding)}


def first_line(text, width, indent):
    padding, style, offsets = layout(indent, «"block"@@"page"»)
    budget = ops.allowance(width, style)
    return ops.wrap(text, padding, budget, offsets)


def format_options(layout, schema):
    keys = [field.name for field in schema]
    if set(keys) != set(layout):
        raise ValueError("unexpected fields")
    return keys
""",
            "formatter_journal.py": r"""from dataclasses import dataclass, fields
from copy import deepcopy
from formatter_api import first_line, format_options


@dataclass(frozen=True)
class FormatterRequest:
    text: object
    width: object
    indent: object

    def arguments(self):
        values = [getattr(self, field.name) for field in fields(self)]
        return deepcopy(values)

    def run(self):
        return first_line(*self.arguments())

    def dump(self):
        names = [key.name for key in fields(self)]
        return dict(zip(names, self.arguments()))

    @classmethod
    def restore(cls, record):
        keys = format_options(record, fields(cls))
        values = [deepcopy(record[name]) for name in keys]
        return cls(*values)


def pending(records, completed):
    for seq, row in enumerate(records):
        if seq not in completed:
            yield seq, FormatterRequest.restore(row)


def resume(records, completed):
    results = dict(completed)
    for seq, job in pending(records, results):
        results[seq] = job.run()
    return [results[i] for i in range(len(records))]


def replay(records):
    output = []
    for record in records:
        entry = FormatterRequest.restore(record)
        output.append(entry.run())
    return output


def revised_record(record, updates):
    original = FormatterRequest.restore(record)
    data = original.dump()
    data.update(updates)
    return FormatterRequest.restore(data).dump()


def load_many(records):
    return [FormatterRequest.restore(row) for row in records]



def retry(record, attempts):
    if attempts < 1:
        raise ValueError("attempts")
    job = FormatterRequest.restore(record)
    return [job.run() for _ in range(attempts)]
""",
        },
    ),
}
