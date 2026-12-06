"""xntp: the rate-based reliable UDP under xnet. Pure state machines; the caller owns the socket and the clock.

Receiver: our implementation of the ACK behaviour observed on the wire and read from the client library.
- Every data packet (probes too) takes a slot in a window indexed by packet id, starting at `head`.
- The peer's `confirm` field (the end of the last ACK it saw) moves `head` to confirm-1.
- An ACK covers head .. end-1 as runs of received/lost (first run = received). It holds back the last 3
  slots (reordering) unless the newest slot is older than one interval or the peer sent FIN.
- While head is still the first packet id seen (and that id is not 0), the ACK carries start 0 and the map
  is prefixed with [0, first id & 0xff].
- ACKs go out on a timer (period = the peer's RTT field, at least 10 ms; 100 ms at first), on each new
  round from the peer, and on a new loss event; only when the window grew, or after 200 ms of silence.
- Loss events and the reported loss rate follow TFRC (RFC 3448 weights).
Sender: ours, kept simple (talk-back is ~15 small packets/s): packet ids from 0, one content id per payload,
retransmit with a new packet id what an ACK reports lost or what stays unacked past the RTO, probe when idle.
"""
import struct
import time

from .wire import ACK, ACK_A, ACK_B, ACK_LEN, DATA, FIN, HDR, MSS, PROBE

U32 = 0xFFFFFFFF
HOLD = 3
WEIGHTS = (1.0, 1.0, 1.0, 1.0, 0.8, 0.6, 0.4, 0.2)
MAX_SLOTS = 81920  # inferred: the client's window capacity
DELIVER_AHEAD = 256  # content ids further ahead than this are refused, as the client does


def sdiff(a, b):
    """a - b as a signed 32-bit number."""
    d = (a - b) & U32
    return d - (1 << 32) if d & 0x80000000 else d


def parse_data(pkt):
    """0501 datagram -> (fields tuple, payload) or None."""
    if len(pkt) < HDR.size:
        return None
    f = HDR.unpack_from(pkt)
    if f[0] != DATA or f[1] != len(pkt):
        return None
    return f, pkt[HDR.size:]


def parse_ack(pkt):
    """0502 datagram -> dict or None."""
    if len(pkt) < ACK_LEN or pkt[:2] != b"\x05\x02":
        return None
    _, n, sec, usec = ACK_A.unpack_from(pkt)
    delay, rate, pmiss = struct.unpack_from("<ddd", pkt, 12)
    rnd, sent, got, start, end, mlen = ACK_B.unpack_from(pkt, 36)
    return dict(sec=sec, usec=usec, delay=delay, rate=rate, pmiss=pmiss, round=rnd, sent=sent, got=got,
                start=start, end=end, map=pkt[ACK_LEN:ACK_LEN + mlen])


def ack_slots(a):
    """Decode an ACK's window -> (first packet id, [received bools]). Handles the first-id prefix form."""
    m, start, end = a["map"], a["start"], a["end"]
    if (start + sum(m)) & U32 != end and start == 0 and len(m) >= 2 and m[0] == 0:
        start, m = (end - sum(m[2:])) & U32, m[2:]
    slots, got = [], True
    for run in m:
        slots += [got] * run
        got = not got
    return start, slots


class Receiver:
    def __init__(self, send, deliver, clock=time.monotonic):
        self.send, self.deliver, self.clock = send, deliver, clock
        self.started, self.deadline, self.ival, self.dispatched = False, None, 0.1, 0.0
        self.head = self.isn = 0
        self.slots = []  # [arrival time (0 = not seen), seen]
        self.last_end, self.last_fb, self.last_arrival, self.echo = 0, 0.0, 0.0, (0, 0)
        self.round = self.round_n = self.prev_round_n = self.peer_sent = 0
        self.rate, self.round_bytes, self.round_t0, self.round_t1 = 0.0, 0, 0.0, 0.0
        self.pmiss, self.sent = 0.0, False
        self.want, self.cache = 0, {}
        self.fin, self.complete = None, False
        self.scan, self.loss_idx, self.loss_time, self.hist = 0, 0, 0.0, []

    def receive(self, pkt):
        # the clock is read where the client reads it: the order of stamps decides ties at the next tick
        now = self.dispatched = self.clock()
        parsed = parse_data(pkt)
        if parsed is None:
            return
        (_, size, pid, cid, confirm, rnd, sent, sec, usec, rtt, flags), payload = parsed
        if self.last_arrival == 0:
            self.last_arrival = now
        if not self.started:
            self.started, self.ival, self.deadline = True, 0.1, now + 0.1
        self.peer_sent = sent
        if self.head < confirm:
            del self.slots[:confirm - self.head - 1]
            self.head = confirm - 1
        if flags & FIN:
            self.fin = cid
        if sdiff(self.round, rnd) < 0:  # a new round from the peer
            if self.round_t0 > 0 and self.round_t1 - self.round_t0 > 0:
                self.rate = self.round_bytes / (self.round_t1 - self.round_t0)
            self.prev_round_n = self.round_n if (rnd - self.round) & U32 < 2 else 0
            self._reply()
            self.round, self.round_t0, self.round_t1, self.round_bytes, self.round_n = rnd, 0.0, 0.0, 0, 1
        else:
            self.round_bytes += 28 + size  # 28: IP + UDP header
            self.round_n += 1
        self.ival = max(rtt / 1e6, 0.01)
        if self.round_t0 == 0:
            self.round_bytes, self.round_t0 = 0, now
        self.round_t1 = now
        if sdiff(pid, self.head + len(self.slots)) >= 0:
            self.last_arrival, self.echo = now, (sec, usec)
        ok = self._take(cid, payload) if not flags & (FIN | PROBE) else 0
        if not self.slots:
            self.isn = self.head = pid
            self.slots = [[self.clock(), True]]
            return
        if ok == 0:
            off = sdiff(pid, self.head)
            if off < 0:
                return
            if off < len(self.slots):
                self.slots[off] = [self.clock(), True]
            elif off < MAX_SLOTS:  # shortcut: a jump past the window capacity is dropped, not wrapped
                self.slots += [[0.0, False] for _ in range(off - len(self.slots))] + [[self.clock(), True]]
            else:
                return
        if self._lost():
            pm = self._pmiss()
            if pm > self.pmiss:
                self.pmiss = pm
                self._reply()
            elif not self.sent:
                self._reply()
        if self.last_arrival > 0 and self.clock() - self.last_fb > self.ival:
            self._reply()

    def timer(self):
        self.dispatched = self.clock()
        self._reply()

    def _take(self, cid, payload):
        d = sdiff(cid, self.want)
        if d < 0:
            return 0
        if d > DELIVER_AHEAD:
            return -1
        self.cache.setdefault(cid, payload)
        out = bytearray()
        while self.want in self.cache:
            out += self.cache.pop(self.want)
            self.want = (self.want + 1) & U32
        if out:
            self.deliver(bytes(out))
        return 0

    def _reply(self):
        now = self.clock()
        self.pmiss = self._pmiss()
        end = self.head + len(self.slots)
        if self.last_fb > 0 and now - self.last_fb > 0.2 and not self.sent and (self.last_end or self.pmiss <= 0.05):
            go = self.last_end != 0 or end != 0
        else:
            go = (self.last_end & U32) < (end & U32)
        if go:
            self.send(self._feedback(now))
        self.sent = go
        if self.fin is not None and sdiff(self.want, self.fin) >= 0:
            self.complete, self.deadline = True, None
            return
        self.deadline = self.dispatched + self.ival  # like libevent: from the time this dispatch began

    def _feedback(self, now):
        n = len(self.slots) - HOLD
        if self.slots and now - self.slots[-1][0] > self.ival or self.fin is not None:
            n = len(self.slots)
        n = max(n, 0)
        end = (self.head + n) & U32
        self.last_end = end
        special = self.isn != 0 and self.isn == self.head
        m = bytearray([0, self.isn & 0xFF] if special else [])
        state, run = True, 0
        for i in range(n):
            if len(m) > 0x1FF:
                break
            if self.slots[i][1] == state:
                run += 1
                if i + 1 < n and run == 255:
                    m += b"\xff\x00"
                    run = 0
            else:
                m.append(run)
                state, run = not state, 1
        m.append(run)
        delay = max(0.015, now - self.last_arrival)
        self.last_fb = now
        return (ACK_A.pack(ACK, ACK_LEN + len(m), *self.echo) + struct.pack("<ddd", delay, self.rate, self.pmiss)
                + ACK_B.pack(self.round, self.peer_sent, self.prev_round_n, 0 if special else self.head, end, len(m))
                + bytes(m))

    def _lost(self):
        """New loss event among the settled slots? Interpolates the lost slots' times like TFRC."""
        size = len(self.slots)
        if size <= 2:
            return False
        k = size - 2
        start = self.scan - self.head if self.head < self.scan else 0
        if start >= k:
            return False
        self.scan = self.head + k
        j = k - 1
        while self.slots[j][0] != 0:
            if j == start:
                return False
            j -= 1
        if j == 0:
            return False
        p = j - 1
        while p >= 0 and self.slots[p][0] == 0:
            p -= 1
        nx = j + 1
        while nx < size and self.slots[nx][0] == 0:
            nx += 1
        if p < 0 or nx >= size:
            return False
        t0, t1 = self.slots[p][0], self.slots[nx][0]
        for i in range(p + 1, nx):  # shortcut: plain linear interpolation; only "not zero" matters later
            self.slots[i][0] = t0 + (t1 - t0) * (i - p) / (nx - p)
        tj = self.slots[j][0]
        if tj <= self.loss_time + self.ival:
            return False
        idx = (self.head + j) & U32
        self.hist = [(idx - self.loss_idx) & U32] + self.hist[:7]
        self.loss_idx, self.loss_time = idx, tj
        return True

    def _pmiss(self):
        n = len(self.hist)
        if not n:
            return 0.0
        open_iv = (self.head - self.loss_idx + len(self.slots)) & U32
        tot0 = open_iv * WEIGHTS[0] + sum(self.hist[i - 1] * WEIGHTS[i] for i in range(1, n))
        tot1 = sum(self.hist[i] * WEIGHTS[i] for i in range(n))
        mean = max(tot0, tot1) / sum(WEIGHTS[:n])
        return 1.0 / mean if mean else 1.0


class Sender:
    """Our sending side. write() queues payload bytes; the caller calls timer() every few ms."""
    WINDOW = 200  # content ids in flight, under the receiver's 256 delivery window
    PROBE_EVERY = 2.0  # as the client does when idle

    def __init__(self, send, clock=time.monotonic, wall=time.time):
        self.send, self.clock, self.wall = send, clock, wall
        self.t0 = self.last_send = self.last_ack = clock()
        self.pid = self.cid = self.confirm = 0
        self.inflight = {}  # pid -> [cid, payload, sent at]
        self.acked = set()  # content ids known delivered, while older ones are still in flight
        self.queue = bytearray()
        self.srtt, self.rttvar = 0.3, 0.15
        self.retransmits = 0

    def _round(self, now):
        return (1 + int((now - self.t0) / 0.005)) & U32  # inferred: the client's rounds tick about every 5 ms

    def _emit(self, cid, payload, now, flags=0):
        w = self.wall()
        sec, usec = int(w), int((w % 1) * 1e6)
        hdr = HDR.pack(DATA, HDR.size + len(payload), self.pid, cid, self.confirm, self._round(now), 0, sec, usec,
                       min(int(self.srtt * 1e6), U32), flags)
        if payload:
            self.inflight[self.pid] = [cid, payload, now]
        self.pid = (self.pid + 1) & U32
        self.last_send = now
        self.send(hdr + payload)

    def write(self, data, now=None):
        self.queue += data
        self.pump(self.clock() if now is None else now)

    def _oldest(self):
        return min((c for c, _, _ in self.inflight.values()), default=self.cid)

    def pump(self, now):
        while self.queue and sdiff(self.cid, self._oldest()) < self.WINDOW:
            chunk = bytes(self.queue[:MSS])
            del self.queue[:MSS]
            self._emit(self.cid, chunk, now)
            self.cid = (self.cid + 1) & U32

    def idle(self):
        return not self.queue and not self.inflight

    def on_ack(self, pkt, now=None):
        now = self.clock() if now is None else now
        a = parse_ack(pkt)
        if a is None:
            return
        self.last_ack = now
        if a["sec"]:
            rt = self.wall() - (a["sec"] + a["usec"] / 1e6)
            sample = rt - a["delay"] if rt > a["delay"] else rt  # the delay has a 15 ms floor; on a LAN rt is less
            if 0 < sample < 10:
                self.rttvar = 0.75 * self.rttvar + 0.25 * abs(self.srtt - sample)
                self.srtt = 0.875 * self.srtt + 0.125 * sample
        if sdiff(a["end"], self.confirm) > 0 and sdiff(a["end"], self.pid) <= 0:
            self.confirm = a["end"]
        start, slots = ack_slots(a)
        lost = []
        for pid in list(self.inflight):
            off = sdiff(pid, start)
            if 0 <= off < len(slots) and slots[off]:
                self.acked.add(self.inflight.pop(pid)[0])
            elif off < len(slots):
                # marked missing, or older than the map: the receiver forgets ids below the confirm we echo,
                # so whatever is still in flight there was reported missing before. Its retransmit gets a new id.
                lost.append(pid)
        for pid in lost:
            self._resend(pid, now)
        if self.inflight:
            low = self._oldest()
            self.acked = {c for c in self.acked if sdiff(c, low) > 0}
        else:
            self.acked.clear()
        self.pump(now)

    def _resend(self, pid, now):
        cid, payload, _ = self.inflight.pop(pid)
        if cid in self.acked:
            return
        self.retransmits += 1
        self._emit(cid, payload, now)

    def rto(self):
        return min(max(self.srtt + 4 * self.rttvar, 0.2), 3.0)

    def timer(self, now=None):
        now = self.clock() if now is None else now
        for pid in [p for p, v in self.inflight.items() if now - v[2] > self.rto()]:
            self._resend(pid, now)
        self.pump(now)
        if now - self.last_send > self.PROBE_EVERY:
            self._emit(0, b"", now, PROBE)
