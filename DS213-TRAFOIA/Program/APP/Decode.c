/********************* DS213 two-fold-scope project addition *******************
  Decode.c - on-device logic capture + protocol decoders (UART/SPI/I2C).

  CaptureRaw() takes ONE fresh acquisition and walks the FPGA's raw sample
  buffer (up to 4096 samples) instead of the 360-px drawn Track[], so there are
  enough samples-per-bit to decode serial traffic. Each sample is reduced to a
  4-bit logic word in gLogic[]:
     CH C / CH D  -> native 1-bit digital inputs  (SmplxD & 1)
     CH A / CH B  -> 8-bit analog, thresholded at the channel's own VMAX/VMIN
                     midpoint (so a logic probe on an analog input reads clean)

  The per-sample read mirrors WaveFormExtract() (Process.c): FPGA_SmplRd(dev)
  returns {analog<<8 | status | digitalbit}; status bits (TRIGG/SCRNF/FULL/EMPTY)
  live in the low byte alongside the digital bit (bit 0).

  DecodeMode() is a blocking modal (like the factory Correction()/SaveBuf and the
  project AutoSet): it owns the screen + keys until exit, then repaints the scope.
  Entered from the front panel by holding K3 (~0.7 s) -> PollControl().

  Decoders are clock/edge driven where possible:
     SPI, I2C  -> sampled on the clock line's edges (no bit-rate guess needed)
     UART      -> async; the bit period is auto-estimated from the shortest run,
                  then 8N1 (LSB-first, idle-high) frames are sliced at bit centres.
*******************************************************************************/
#include "Sys.h"
#include "Decode.h"

u8  gLogic[DEC_MAX];
u16 gLogicN;

/* debug (host DBIT/DDEC): CH A/B captured peak min/max from the last CaptureRaw,
   so the host can see the threshold the on-device decoder actually used.          */
u8  gDbgLo[2] = { 0, 0 }, gDbgHi[2] = { 0, 0 };

/* cached A/B logic-threshold midpoint from the last good CaptureRaw. The trigger
   level for the FALL-edge UART arm comes from here, so DecAcquire can SKIP its
   level-measuring pre-fill acquisition on every capture but the first -- that
   pre-fill was a whole extra ~13 ms blind window per frame, the dominant cause of
   the "counter skips values" gap between snapshots. Invalidated when the source
   channel or protocol changes (DecLvlReset).                                       */
static u8 gLvlMid[2];
static u8 gLvlOk[2] = { 0, 0 };
void DecLvlReset(void) { gLvlOk[0] = 0; gLvlOk[1] = 0; }

extern void SmplStart(void);
extern u8   FPGA_CtrlRW(u8 Dev, u8 Cmd);
extern void DisplayWaveForm(void);
extern void DispStr(u16 x, u16 y, u16 Color, u8 Mode, u8 *Str);

#define DEC_FILL_WAIT 800     /* bounded poll for buffer-FULL (anti-freeze + keep the UI snappy;
                                 a 9600 burst triggers in <15 ms, so 800 ms is ample headroom) */
#define DEC_PRE_T0    4       /* pre-trigger depth (30*T_0=~120 samples) so a trigger-aligned
                                 capture has idle-high BEFORE the start bit for the idle-gate */
#define DEC_UART_TRIES 4      /* retry a UART capture this many times until a clean lock, so a
                                 capture that lands in a bursty line's idle gap isn't shown blank */
#define DEC_UART_MINPR 2      /* AUTO: a lock needs >=this many printable bytes (rejects the
                                 half-baud all-junk frames and 1-byte burst-tail mis-locks)      */

/* ===================== raw logic capture ================================== */
extern u8  FPGA_ByteRd(u8 Dev, u8 Cmd);
extern u16 Vt[];                                  /* per-channel trigger level (side array) */

/* one fresh acquisition into the FPGA buffer. trigCh 0..3 = arm a FALLING-edge
   trigger on that channel (auto-level at its captured midpoint) so a bursty,
   idle-high line (UART) is captured starting AT a real edge instead of landing in
   the idle gap; 0xFF = free-run (clock-driven SPI/I2C, which self-frame on edges).
   Falls back to free-run if the channel shows no real swing. Bounded waits.       */
static void DecAcquire(u8 trigCh)
{
  u16 i;
  Menu[RUN].Val = SMPL;                           /* SmplStart() no-ops in HOLD */

  if (trigCh < 4) {
    u8  dev = (trigCh == 1 || trigCh == 3) ? B_D_CH : A_C_CH;
    u8  vmx, vmn, mid, haveMid = 0;
    /* A/B trigger level: reuse the midpoint the last capture already measured (the
       line level doesn't move between snapshots), so we can arm the FALL trigger
       WITHOUT a separate level-measuring acquisition -- one capture per frame, half
       the blind gap. Only the first capture (or after a src/proto change) pre-fills. */
    if (trigCh < 2 && gLvlOk[trigCh]) { mid = gLvlMid[trigCh]; haveMid = 1; }
    if (!haveMid) {                                /* pre-fill (free-run) to measure the level */
      SmplStart(); Delay_mS(2);
      for (i = 0; i < DEC_FILL_WAIT; i++) {
        if ((FPGA_CtrlRW(CH_A, SMPL_ST) | FPGA_CtrlRW(CH_B, SMPL_ST)) & (FULL | SCRNF)) break;
        if (KeyAct || LongKey) return;              /* stay responsive: a keypress aborts */
        Delay_mS(1);
      }
      vmx = FPGA_ByteRd(dev, VMAX); vmn = FPGA_ByteRd(dev, VMIN);
      if (vmx > (u8)(vmn + 6)) { mid = (u8)(((u16)vmx + vmn) / 2); haveMid = 1; }
    }
    if (haveMid) {                                 /* a real swing -> trigger-align */
      u8 saveTrg = Menu[TRG].Val, saveSrc = Menu[V_T].Src, saveT0 = Menu[T_0].Val;
      u16 saveVt = Vt[trigCh];
      Menu[TRG].Val = 0;                           /* FALL (start-bit edge)         */
      Menu[V_T].Src = trigCh;
      Menu[T_0].Val = DEC_PRE_T0;                  /* pre-trigger idle in the buffer */
      Vt[trigCh] = mid;                            /* level = captured/cached midpoint */
      u8 got = 0;
      Trigg = 0; ScrnF = 0;
      SmplStart();                                 /* re-arms with the FALL trigger  */
      for (i = 0; i < DEC_FILL_WAIT; i++) {        /* wait for a FRESH trigger+fill  */
        if ((FPGA_CtrlRW(CH_A, SMPL_ST) | FPGA_CtrlRW(CH_B, SMPL_ST)) & FULL) { got = 1; break; }
        if (KeyAct || LongKey) break;              /* stay responsive: a keypress aborts */
        Delay_mS(1);
      }
      Menu[TRG].Val = saveTrg; Menu[V_T].Src = saveSrc; Menu[T_0].Val = saveT0;
      Vt[trigCh] = saveVt;
      if (!got && !(KeyAct || LongKey)) {          /* trigger never fired (line idle/gone):
                                                      drop the stale cache and FREE-RUN so we
                                                      scan FRESH data, not the old buffer.    */
        if (trigCh < 2) gLvlOk[trigCh] = 0;
        SmplStart(); Delay_mS(2);
        for (i = 0; i < DEC_FILL_WAIT; i++) {
          if ((FPGA_CtrlRW(CH_A, SMPL_ST) | FPGA_CtrlRW(CH_B, SMPL_ST)) & (FULL | SCRNF)) break;
          if (KeyAct || LongKey) break;
          Delay_mS(1);
        }
      }
      return;
    }
    return;                                        /* weak signal: keep the free-run */
  }

  SmplStart(); Delay_mS(2);                        /* free-run (clock-driven decoders) */
  for (i = 0; i < DEC_FILL_WAIT; i++) {
    if ((FPGA_CtrlRW(CH_A, SMPL_ST) | FPGA_CtrlRW(CH_B, SMPL_ST)) & (FULL | SCRNF)) break;
    if (KeyAct || LongKey) return;                 /* stay responsive: a keypress aborts */
    Delay_mS(1);
  }
}

u16 CaptureRaw(u8 trigCh)
{
  u16 i;
  u8  saveRun = Menu[RUN].Val;
  u8  aLo = 255, aHi = 0, bLo = 255, bHi = 0;
  int aMid, bMid, aMarg, bMarg, aHiT, aLoT, bHiT, bLoT;
  u8  aSt = 1, bSt = 1;                            /* logic state, idle-high seed */

  DecAcquire(trigCh);

  /* pass 1: the analog channels' ACTUAL peak min/max in THIS capture buffer, so
     the logic threshold tracks the real signal level instead of the FPGA measure
     regs (which can be stale/off-screen and were mis-detecting the UART).        */
  FPGA_DataWr(A_C_CH, SMPL_RPTR, 0);
  FPGA_DataWr(B_D_CH, SMPL_RPTR, 0);
  for (i = 0; i < DEC_MAX; i++) {
    u32 ac = FPGA_SmplRd(A_C_CH);
    u32 bd = FPGA_SmplRd(B_D_CH);
    u8  av, bv;
    if ((ac | bd) & EMPTY) break;
    av = (u8)((ac >> 8) & 0xFF); bv = (u8)((bd >> 8) & 0xFF);
    if (av < aLo) aLo = av;
    if (av > aHi) aHi = av;
    if (bv < bLo) bLo = bv;
    if (bv > bHi) bHi = bv;
  }

  /* threshold = midpoint of the captured peaks; +/- margin = hysteresis band so
     noise around the crossing can't produce phantom edges (margin <= span/8 keeps
     both thresholds strictly inside [lo,hi], so they never saturate at 0/255).    */
  aMid = ((int)aLo + aHi) / 2; bMid = ((int)bLo + bHi) / 2;
  aMarg = (aHi - aLo) / 8; if (aMarg < 2) aMarg = 2;
  bMarg = (bHi - bLo) / 8; if (bMarg < 2) bMarg = 2;
  aHiT = aMid + aMarg; aLoT = aMid - aMarg;
  bHiT = bMid + bMarg; bLoT = bMid - bMarg;
  gDbgLo[0] = aLo; gDbgHi[0] = aHi; gDbgLo[1] = bLo; gDbgHi[1] = bHi;
  /* cache the per-channel midpoint for the next capture's trigger arm (only when the
     channel showed a real swing, so a flat/empty buffer can't poison the level).     */
  if (aHi > (u8)(aLo + 6)) { gLvlMid[0] = (u8)aMid; gLvlOk[0] = 1; } else gLvlOk[0] = 0;
  if (bHi > (u8)(bLo + 6)) { gLvlMid[1] = (u8)bMid; gLvlOk[1] = 1; } else gLvlOk[1] = 0;

  /* pass 2: reclassify the same buffer with the hysteresis thresholds */
  FPGA_DataWr(A_C_CH, SMPL_RPTR, 0);
  FPGA_DataWr(B_D_CH, SMPL_RPTR, 0);
  for (i = 0; i < DEC_MAX; i++) {
    u32 ac = FPGA_SmplRd(A_C_CH);
    u32 bd = FPGA_SmplRd(B_D_CH);
    int av, bv;
    u8  b = 0;
    if ((ac | bd) & EMPTY) break;
    av = (int)((ac >> 8) & 0xFF); bv = (int)((bd >> 8) & 0xFF);
    if      (av >= aHiT) aSt = 1;
    else if (av <= aLoT) aSt = 0;                 /* else: hold (hysteresis)     */
    if      (bv >= bHiT) bSt = 1;
    else if (bv <= bLoT) bSt = 0;
    if (aSt)    b |= DL_A;
    if (bSt)    b |= DL_B;
    if (ac & 1) b |= DL_C;
    if (bd & 1) b |= DL_D;
    gLogic[i] = b;
  }
  gLogicN = i;

  Menu[RUN].Val = saveRun;
  return gLogicN;
}

/* host debug (Control.c DBIT): one fresh acquisition, copy a channel's RAW analog
   bytes (ch 0=A 1=B) straight out so the host sees the pre-threshold signal and can
   reproduce/redesign the threshold + bit-slicing off-device. Returns sample count. */
u16 CaptureAnalog(u8 ch, u8 *out, u16 max)
{
  u16 i, n = 0;
  u8  saveRun = Menu[RUN].Val;
  u8  dev = (ch == 1) ? B_D_CH : A_C_CH;
  DecLvlReset();                                  /* DBIT = FRESH acquisition: never reuse a
                                                     cached trigger level from a prior decode */
  DecAcquire(ch);                                 /* trigger-align on this channel */
  FPGA_DataWr(dev, SMPL_RPTR, 0);
  for (i = 0; i < DEC_MAX && n < max; i++) {
    u32 s = FPGA_SmplRd(dev);
    if (s & EMPTY) break;
    out[n++] = (u8)((s >> 8) & 0xFF);
  }
  Menu[RUN].Val = saveRun;
  return n;
}

/* ===================== decoded-byte store ================================= */
#define DEC_BYTES_MAX 240
static u8  gByteVal[DEC_BYTES_MAX];   /* decoded data bytes (hex/ascii view)   */
static u8  gByteTag[DEC_BYTES_MAX];   /* per-byte marker: 0 data, see DT_* below*/
static u16 gByteN;
static u8  gLastProto;                 /* last protocol decoded (for host DLOG)  */
static const char *gMsg;              /* short status line (e.g. "no edges")   */

#define DT_DATA  0
#define DT_ADDR  1   /* I2C address byte           */
#define DT_NAK   2   /* I2C byte was NAKed         */
#define DT_MISO  3   /* SPI MISO (vs MOSI) byte    */

/* level of one logic line at sample i */
#define LV(i, mask)  ((gLogic[i] & (mask)) ? 1 : 0)

/* UART baud -> samples/bit, derived from the rate the FPGA samples the buffer at:
   raw_sample_ns = (time_per_div / 30 px) * 1024 / BASE_KP1[TIM]  (matches the OEM
   pixel<->sample interpolation in WaveFormExtract). baud 0 = AUTO (estimate from
   the shortest run). Set the scope timebase so a frame fits in 4096 samples.     */
const u32 TDIV_NS[22] = {                /* project: also used by Process.c */
  1000000000u, 500000000u, 200000000u, 100000000u, 50000000u, 20000000u,
  10000000u, 5000000u, 2000000u, 1000000u, 500000u, 200000u,
  100000u, 50000u, 20000u, 10000u, 5000u, 2000u, 1000u, 500u, 200u, 100u };
static const u32 BAUDS[] = { 0, 9600, 19200, 38400, 57600, 115200 };
#define NBAUD (sizeof(BAUDS) / sizeof(BAUDS[0]))
static u8  gBaudIx   = 1;               /* index into BAUDS[]; 0 = AUTO, default 9600.
                                          AUTO is demoted from the default because at the
                                          fixed UART timebase it can only frame <=19200 and
                                          a wrong pick forces a recapture (= a skipped stream
                                          window); the common case is a known fixed rate.    */
static u32 gAutoBaud = 0;               /* baud AUTO settled on (0 = shortest-run estimate) */

static u16 SamplesPerBit(u32 baud)
{
  u32 ts = Menu[TIM].Val;
  u64 sample_ns, spb;
  if (ts >= 22 || baud == 0) return 0;
  sample_ns = (u64)TDIV_NS[ts] * 1024 / (30u * BASE_KP1[ts]);
  if (sample_ns == 0) return 0;
  spb = (1000000000ull / baud) / sample_ns;
  return (u16)(spb < 1 ? 1 : spb);
}

/* choose the timebase (TIM index) that gives a clean ~20 samples/bit for `baud`
   while still fitting several bytes in the 4096-sample buffer -- so the UART page
   "just works" without the user setting the scope's time/div by hand.             */
#define UART_TIM_DEFAULT 12              /* 100us/div: frames 9600..38400 at entry  */
static u8 PickTimebase(u32 baud)
{
  u8  ts, best = UART_TIM_DEFAULT;
  int bestd = 1 << 30;
  if (!baud) return UART_TIM_DEFAULT;
  for (ts = 0; ts < 22; ts++) {
    u32 sample_ns = (u32)((u64)TDIV_NS[ts] * 1024 / (30u * BASE_KP1[ts]));
    u32 spb;
    int d;
    if (!sample_ns) continue;
    spb = (u32)((1000000000ull / baud) / sample_ns);
    if (spb < 12) continue;                           /* need plenty of samples/bit  */
    if (4096u / (10u * spb) < 4) continue;            /* must fit >=4 bytes in buffer */
    d = (int)spb - 30; if (d < 0) d = -d;             /* target ~30 samples/bit (robust) */
    if (d < bestd) { bestd = d; best = ts; }
  }
  return best;
}

/* ===================== UART (async, 8N1, idle high) ======================= */
static void DecUart(u8 src, u16 bitOv)
{
  u16 i, run = 1, minRun = 0xFFFF, bit;
  u8  prev;
  gByteN = 0;
  if (gLogicN < 16) { gMsg = "no signal"; return; }

  if (bitOv) bit = bitOv;                          /* fixed baud -> samples/bit */
  else {                                           /* AUTO: bit period ~= shortest run */
    prev = LV(0, src);
    for (i = 1; i < gLogicN; i++) {
      u8 cur = LV(i, src);
      if (cur == prev) run++;
      else { if (run < minRun) minRun = run; run = 1; prev = cur; }
    }
    if (minRun == 0xFFFF || minRun < 1) { gMsg = "no edges"; return; }
    bit = minRun;
  }
  if (bit < 1) bit = 1;

  /* Robust 8N1 slicing: a frame is accepted only when its STOP bit reads high; a
     bad stop means we mis-framed, so we re-seek the start by ONE sample instead of
     skipping a whole frame (this self-aligns a window that begins mid-burst). Until
     the first frame is confirmed (locked), a start must be preceded by >=1.5 bit-
     times of idle-high so a capture that opens inside a data byte can't lock onto a
     data-bit edge -- which was the source of the AA/6A garbage on bursty UART.      */
  {
    u16 idle = bit + bit / 2;
    u8  locked = 0;
    i = 1;
    while (i < gLogicN && gByteN < DEC_BYTES_MAX) {
      u32 e;
      u16 b, hrun;
      u8  val;
      if (!(LV(i - 1, src) == 1 && LV(i, src) == 0)) { i++; continue; } /* falling edge */
      e = i;
      if (e + (u32)bit * 9 + bit / 2 >= gLogicN) break;     /* no room for a full frame */
      if (LV(e + bit / 2, src)) { i++; continue; }          /* start bit must be low    */
      if (!locked) {                                        /* require leading idle-high */
        for (hrun = 0, b = 1; b <= idle && e >= b; b++) {
          if (LV(e - b, src)) hrun++; else break;
        }
        if (hrun < idle) { i++; continue; }
      }
      val = 0;
      for (b = 0; b < 8; b++)
        if (LV(e + bit + (u32)b * bit + bit / 2, src)) val |= (u8)(1u << b);
      if (!LV(e + (u32)bit * 9 + bit / 2, src)) { i++; continue; }  /* stop must be high */
      locked = 1;
      gByteTag[gByteN] = DT_DATA;
      gByteVal[gByteN++] = val;
      i = e + (u32)bit * 10;                                /* advance past the frame   */
    }
  }
  if (gByteN == 0) gMsg = "no frames";
}

/* count printable-ASCII bytes in the current decode (auto-baud scoring) */
static u16 PrintableCount(void)
{
  u16 i, n = 0;
  for (i = 0; i < gByteN; i++)
    if (gByteVal[i] >= 0x20 && gByteVal[i] < 0x7F) n++;
  return n;
}

/* Is the current decode a "real" frame worth keeping? A line-oriented stream carries a
   CR/LF terminator with some printable text -- true even for a 1-digit "1\r\n" -- so we
   accept that; otherwise demand a solidly-printable run. This rejects 1-2 byte burst-
   tail mis-locks ("H") and high-bit junk in BOTH the fixed-baud and AUTO paths, and
   drives the capture RETRY + shell append (raw bytes still reach the hex grid/DLOG).   */
static u8 FrameOk(void)
{
  u16 i, pr = 0, term = 0;
  if (gByteN == 0) return 0;
  for (i = 0; i < gByteN; i++) {
    u8 c = gByteVal[i];
    if (c >= 0x20 && c < 0x7F) pr++;
    else if (c == '\n' || c == '\r') term++;
  }
  if (term && pr) return 1;
  return (pr >= DEC_UART_MINPR && pr * 100u >= (u32)gByteN * 55u);
}

/* AUTO baud: decode at each standard rate (plus the shortest-run estimate) and
   keep whichever yields the most printable ASCII -- "auto find readable text".
   Leaves the winning decode in gByteVal[]/gByteN and the rate in gAutoBaud.     */
static void DecUartAuto(u8 src)
{
  u16 bi, i, bestN = 0, bestPr = 0;
  u32 bestBaud = 0;
  u8  bestVal[DEC_BYTES_MAX], bestTag[DEC_BYTES_MAX];

  /* DecUart() now emits ONLY stop-verified frames, so the count of decoded bytes is
     itself the quality score -- the wrong rate frames little/nothing. Keep whichever
     rate yields the most cleanly-framed bytes (printable count breaks ties), so the
     scan works for binary counters too, not just printable ASCII.                   */
  for (bi = 1; bi < NBAUD; bi++) {                  /* fixed standard rates */
    u16 spb = SamplesPerBit(BAUDS[bi]);
    if (spb < 10) continue;                         /* <10 samples/bit -> unreliable; also
                                                       rejects the half-baud false-frame trap */
    DecUart(src, spb);
    { u16 pr = PrintableCount();
      /* printable count is the strongest signal of the RIGHT rate (the wrong rate
         frames high-bit junk); framed-byte count breaks ties for binary streams.    */
      if (pr > bestPr || (pr == bestPr && gByteN > bestN)) {
        bestN = gByteN; bestPr = pr; bestBaud = BAUDS[bi];
        for (i = 0; i < gByteN; i++) { bestVal[i] = gByteVal[i]; bestTag[i] = gByteTag[i]; }
      } }
  }
  /* keep the best fixed-rate decode (most printable, then most framed bytes); the
     FrameOk() gate in DecRun/TermAppend decides if it's real and whether to retry --
     so raw bytes still reach the hex grid even when the shell rejects the frame.       */
  gAutoBaud = bestBaud;
  gByteN = bestN;
  for (i = 0; i < bestN; i++) { gByteVal[i] = bestVal[i]; gByteTag[i] = bestTag[i]; }
  gMsg = bestN ? 0 : "no frames";
}

/* ===================== SPI (clock-driven, mode 0 default) ================== *
   Sampled on the SCLK edge; data captured MSB-first into 8-bit bytes. Both MOSI
   and (when present) MISO are decoded, tagged so the view distinguishes them.
   CS (chip-select, active low) gates sampling and frames byte boundaries.       */
static void DecSpi(u8 clk, u8 mosi, u8 miso, u8 cs)
{
  u16 i;
  u8  cnt = 0; u8 mo = 0, mi = 0;
  u8  prevClk;
  gByteN = 0;
  if (gLogicN < 4) { gMsg = "no signal"; return; }
  prevClk = LV(0, clk);
  for (i = 1; i < gLogicN && gByteN < DEC_BYTES_MAX - 1; i++) {
    if (cs && LV(i, cs)) { cnt = 0; mo = mi = 0; prevClk = LV(i, clk); continue; } /* CS idle high */
    u8 c = LV(i, clk);
    if (prevClk == 0 && c == 1) {                     /* rising edge = sample (CPOL0/CPHA0) */
      mo = (u8)((mo << 1) | LV(i, mosi));
      if (miso) mi = (u8)((mi << 1) | LV(i, miso));
      if (++cnt == 8) {
        gByteTag[gByteN] = DT_DATA; gByteVal[gByteN++] = mo;
        if (miso && gByteN < DEC_BYTES_MAX) { gByteTag[gByteN] = DT_MISO; gByteVal[gByteN++] = mi; }
        cnt = 0; mo = mi = 0;
      }
    }
    prevClk = c;
  }
  if (gByteN == 0) gMsg = "no clocks";
}

/* ===================== I2C (clock-driven) ================================== *
   START = SDA falls while SCL high; STOP = SDA rises while SCL high. Bits are
   sampled on SCL rising edges, MSB-first; every 9th bit is the ACK/NAK. The 1st
   byte after START is the address; a NAKed byte is tagged.                      */
static void DecI2c(u8 scl, u8 sda)
{
  u16 i;
  u8  inFrame = 0, cnt = 0, val = 0, isFirst = 0;
  u8  prevScl, prevSda;
  gByteN = 0;
  if (gLogicN < 4) { gMsg = "no signal"; return; }
  prevScl = LV(0, scl); prevSda = LV(0, sda);
  for (i = 1; i < gLogicN && gByteN < DEC_BYTES_MAX; i++) {
    u8 cl = LV(i, scl), da = LV(i, sda);
    if (cl == 1 && prevScl == 1) {                    /* SCL high: look for START/STOP */
      if (prevSda == 1 && da == 0) { inFrame = 1; cnt = 0; val = 0; isFirst = 1; } /* START */
      else if (prevSda == 0 && da == 1) { inFrame = 0; }                            /* STOP  */
    }
    if (inFrame && prevScl == 0 && cl == 1) {         /* SCL rising = sample a bit */
      if (cnt < 8) { val = (u8)((val << 1) | da); cnt++; }
      else {                                          /* 9th clock = ACK/NAK */
        if (gByteN < DEC_BYTES_MAX) {
          gByteTag[gByteN] = isFirst ? DT_ADDR : (da ? DT_NAK : DT_DATA);
          gByteVal[gByteN++] = val;
        }
        cnt = 0; val = 0; isFirst = 0;
      }
    }
    prevScl = cl; prevSda = da;
  }
  if (gByteN == 0) gMsg = "no start";
}

/* ===================== modal UI =========================================== */
typedef enum { P_UART, P_SPI, P_I2C, P_END } proto_t;
static const char *PNAME[P_END] = { "UART", "SPI ", "I2C " };

/* channel labels for the 4 logic lines, indexed by bit position (A=0..D=3) */
static const char *CHNAME[4] = { "A", "B", "C", "D" };
static u8 maskBit(u8 mask) { return mask == DL_A ? 0 : mask == DL_B ? 1 : mask == DL_C ? 2 : 3; }

static void DecRun(proto_t p, u8 uartSrc, u8 tries)
{
  gMsg = 0;
  gLastProto = (u8)p;
  if (p == P_UART) {
    /* trigger-align on the source line (idle-high, bursty) and RETRY: a single window
       often lands in the inter-burst idle gap (or mis-locks), so re-capture until a
       clean frame appears instead of showing the user a blank/garbage line. In LIVE
       streaming `tries`==1: each retry discards a whole stream window, so for a
       continuous source one capture-per-frame maximises the capture duty cycle (fewer
       skipped reads); the single-shot/headless path keeps the full retry budget.       */
    u8 t;
    if (tries < 1) tries = 1;
    for (t = 0; t < tries; t++) {
      CaptureRaw(maskBit(uartSrc));
      if (gBaudIx == 0) DecUartAuto(uartSrc);
      else              DecUart(uartSrc, SamplesPerBit(BAUDS[gBaudIx]));
      if (FrameOk()) break;                              /* got a real line -> done */
      if (KeyAct || LongKey) break;                      /* a keypress -> stop retrying, handle it */
    }
  } else {
    CaptureRaw((u8)0xFF);                                 /* SPI/I2C free-run (clock-driven) */
    if (p == P_SPI) DecSpi(DL_C, DL_A, DL_B, DL_D);       /* CLK=C MOSI=A MISO=B CS=D */
    else            DecI2c(DL_C, DL_D);                   /* SCL=C SDA=D              */
  }
}

/* host debug (Control.c DDEC <proto> <baudIx> <srcBit>): run one decode on a fresh
   capture, off the front panel, leaving the bytes in gByteVal[] for DecodeRaw().    */
u16 DecodeOnce(u8 proto, u8 baudIx, u8 srcBit)
{
  u8 src = (u8)(1u << (srcBit & 3));
  u8 saveTIM = Menu[TIM].Val;
  gMsg = 0;
  gLastProto = (proto < P_END) ? proto : P_UART;
  gBaudIx = (baudIx < NBAUD) ? baudIx : 0;
  DecLvlReset();                                        /* re-measure: host may switch ch/signal */
  if (gLastProto == P_UART) {                            /* mirror the modal: auto-timebase + retry */
    u8 t;
    Menu[TIM].Val = gBaudIx ? PickTimebase(BAUDS[gBaudIx]) : UART_TIM_DEFAULT;
    for (t = 0; t < DEC_UART_TRIES; t++) {
      CaptureRaw((u8)(srcBit & 3));
      if (gBaudIx == 0) DecUartAuto(src);
      else              DecUart(src, SamplesPerBit(BAUDS[gBaudIx]));
      if (FrameOk()) break;
      if (KeyAct || LongKey) break;                      /* host-side abort path stays responsive too */
    }
  } else {
    CaptureRaw((u8)0xFF);
    if (gLastProto == P_SPI) DecSpi(DL_C, DL_A, DL_B, DL_D);
    else                     DecI2c(DL_C, DL_D);
  }
  Menu[TIM].Val = saveTIM;
  return gByteN;
}

/* copy the last decode's raw data bytes out (host DDEC payload) */
u16 DecodeRaw(u8 *out, u16 max)
{
  u16 i, n = (gByteN > max) ? max : gByteN;
  for (i = 0; i < n; i++) out[i] = gByteVal[i];
  return n;
}

/* baud the last UART decode used (fixed rate or the AUTO-settled rate) */
u32 DecodeBaud(void) { return gBaudIx ? BAUDS[gBaudIx] : gAutoBaud; }

#define DEC_COLS 10                   /* bytes per row (fits the 400px screen)   */
#define DEC_ROWS 11

/* per-byte hex colour by tag: data=green, addr=yellow, NAK=red, MISO=cyan */
static u16 TagColor(u8 tag)
{
  return tag == DT_ADDR ? YEL : tag == DT_NAK ? RED : tag == DT_MISO ? CYAN : GRN;
}

static void DecDraw(proto_t p, u8 uartSrc, u16 scroll, u8 live)
{
  char ln[44];
  u16 row, col, k;

  Hw.pClrScrn(BLK);
  snprintf(ln, sizeof ln, "DECODE %s  smpl:%u  bytes:%u%s",
           PNAME[p], (unsigned)gLogicN, (unsigned)gByteN, live ? "  *LIVE*" : "");
  DispStr(4, 4, live ? GRN : WHT, CHAR, (u8 *)ln);

  if (p == P_UART) {
    u16 spb = SamplesPerBit(BAUDS[gBaudIx]);
    if (gBaudIx == 0)
      snprintf(ln, sizeof ln, "src CH %s  8N1  baud:AUTO(%u)",
               CHNAME[maskBit(uartSrc)], (unsigned)gAutoBaud);
    else snprintf(ln, sizeof ln, "src CH %s  8N1  baud:%u (%u smpl/bit)",
                  CHNAME[maskBit(uartSrc)], (unsigned)BAUDS[gBaudIx], (unsigned)spb);
  } else if (p == P_SPI)
    snprintf(ln, sizeof ln, "CLK=C MOSI=A MISO=B CS=D mode0");
  else
    snprintf(ln, sizeof ln, "SCL=C SDA=D  (A=addr R=nak)");
  DispStr(4, 20, GRAY, CHAR, (u8 *)ln);

  if (gMsg) DispStr(4, 40, YEL, CHAR, (u8 *)gMsg);

  for (row = 0; row < DEC_ROWS; row++) {
    u16 base = scroll + row * DEC_COLS;
    u16 y = 56 + row * 14;
    char a[2] = { 0, 0 };
    if (base >= gByteN) break;
    snprintf(ln, sizeof ln, "%03X:", (unsigned)base);
    DispStr(4, y, GRAY, CHAR, (u8 *)ln);                 /* row offset label    */
    for (col = 0; col < DEC_COLS; col++) {
      k = base + col;
      if (k >= gByteN) break;
      u16 x = 4 + 5 * 8 + col * 3 * 8;                   /* "XX " = 3 chars wide */
      snprintf(ln, sizeof ln, "%02X", gByteVal[k]);
      DispStr(x, y, TagColor(gByteTag[k]), CHAR, (u8 *)ln);
      a[0] = (gByteVal[k] >= 0x20 && gByteVal[k] < 0x7F) ? (char)gByteVal[k] : '.';
      DispStr(4 + 36 * 8 + col * 8, y, CYAN, CHAR, (u8 *)a); /* ascii column    */
    }
  }

  DispStr(4, 226, GRAY, CHAR,
          (p == P_UART) ? (u8 *)"K1run K2clr hK2exit K3proto hK3src K4baud hK4term"
                        : (u8 *)"K1run K2clr hK2exit K3proto enc:page hK4term");
}

/* ===================== "shell" terminal view ============================== *
   A real rolling console: TermAppend() accumulates each capture's decoded bytes
   into a ring (each frame separated by a newline) so the view behaves like a live
   serial terminal -- new data pushes the screen up. The byte stream is rendered as
   flowing green text honouring \n (newline), \r (ignored) and \t (space), with
   non-printables -> '.', wrapped at TERM_COLS. Rows are space-padded and drawn in
   place (no per-frame screen clear) so live streaming does not flicker.           */
#define TERM_COLS 48
#define TERM_GUT   6            /* left line-number gutter: 5 digits + a space */
#define TERM_TXT   (TERM_COLS - TERM_GUT)   /* text columns after the gutter (42) */
#define TERM_ROWS 13
#define TERM_X0   4
#define TERM_Y0   22
#define TERM_RING 4096

static u8  gTermBuf[TERM_RING];
static u16 gTermLen;
static u16 gTermSig;                    /* signature of last appended capture (dedup) */
static u32 gRxLines;                    /* running count of console lines received (gutter) */

static void TermReset(void) { gTermLen = 0; gTermSig = 0xFFFF; gRxLines = 0; }

/* push one byte into the ring, dropping the oldest quarter when it fills */
static void TermPush(u8 c)
{
  if (gTermLen >= TERM_RING) {
    u16 k, sh = TERM_RING / 4;
    for (k = sh; k < TERM_RING; k++) gTermBuf[k - sh] = gTermBuf[k];
    gTermLen = TERM_RING - sh;
  }
  gTermBuf[gTermLen++] = c;
}

/* append the current decode (gByteVal[0..gByteN]) to the ring as one console line.
   Skips a capture identical to the previous one (static-signal de-spam). The shell is
   a TEXT console: non-printable bytes are dropped (a mis-framed/noise byte shows as a
   short line, not stray glyphs -- the hex GRID view still shows every raw byte). One
   newline per frame: only add a separator if the data didn't already end the line, so
   a stream that already carries CR/LF (e.g. "1234\r\n") doesn't render double-spaced. */
static void TermAppend(void)
{
  u16 i, sig;
  if (!FrameOk()) return;               /* don't append junk/mis-lock frames to the console */
  sig = gByteN;
  for (i = 0; i < gByteN; i++) sig = (u16)(sig * 31u + gByteVal[i]);
  if (sig == gTermSig) return;
  gTermSig = sig;
  for (i = 0; i < gByteN; i++) {
    u8 c = gByteVal[i];
    if ((c >= 0x20 && c < 0x7F) || c == '\n' || c == '\r' || c == '\t') TermPush(c);
  }
  if (gByteVal[gByteN - 1] != '\n') TermPush('\n');   /* end the line if data didn't */
  gRxLines++;                                          /* one more console line received */
}

/* host TBUF: copy the shell ring out so the terminal screen is inspectable over USB
   (it persists after the modal exits, like the decoded-byte store). */
u16 TermBuffer(u8 *out, u16 max)
{
  u16 i, n = (gTermLen > max) ? max : gTermLen;
  for (i = 0; i < n; i++) out[i] = gTermBuf[i];
  return n;
}

/* total wrapped-line count (for scroll clamp / live auto-tail) */
static u16 TermLines(void)
{
  u16 i, col = 0, line = 0;
  for (i = 0; i < gTermLen; i++) {
    u8 b = gTermBuf[i];
    if (b == '\r') continue;
    if (b == '\n') { col = 0; line++; continue; }
    if (++col >= TERM_TXT) { col = 0; line++; }
  }
  return (u16)(line + (col ? 1 : 0));
}

static void TermDraw(proto_t p, u8 uartSrc, u16 scroll, u8 clear, u8 live)
{
  char grid[TERM_ROWS][TERM_COLS + 1];
  char hdr[56];
  u16  i, col = 0, line = 0, r, c, h;

  for (r = 0; r < TERM_ROWS; r++) {     /* blank the window (space-pad rows) */
    for (c = 0; c < TERM_COLS; c++) grid[r][c] = ' ';
    grid[r][TERM_COLS] = 0;
  }
  for (i = 0; i < gTermLen; i++) {      /* lay the stream into the visible window (after gutter) */
    u8 b = gTermBuf[i];
    if (b == '\r') continue;
    if (b == '\n') { col = 0; line++; continue; }
    if (line >= scroll && (u16)(line - scroll) < TERM_ROWS)
      grid[line - scroll][TERM_GUT + col] = (b == '\t') ? ' ' : (b >= 0x20 && b < 0x7F) ? (char)b : '.';
    if (++col >= TERM_TXT) { col = 0; line++; }
  }
  { /* left gutter: the running received-line number for each visible logical line */
    u16 total = TermLines();
    u32 base = (gRxLines > total) ? gRxLines - total : 0;
    for (r = 0; r < TERM_ROWS; r++) {
      if ((u32)(scroll + r) < total) {
        char g[10];
        snprintf(g, sizeof g, "%5lu ", (unsigned long)((base + scroll + r + 1) % 100000u));
        for (c = 0; c < TERM_GUT; c++) grid[r][c] = g[c];
      }
    }
  }

  if (clear) Hw.pClrScrn(BLK);
  { const char *st = live ? "LIVE" : "HOLD";   /* streaming vs single-frame */
    if (p == P_UART) {                  /* UART: channel, rate, 8N1, lines-received, state */
      if (gBaudIx == 0)
        snprintf(hdr, sizeof hdr, "UART CH%s AUTO(%u) 8N1 L%lu %s",
                 CHNAME[maskBit(uartSrc)], (unsigned)gAutoBaud,
                 (unsigned long)gRxLines, st);
      else
        snprintf(hdr, sizeof hdr, "UART CH%s %u 8N1 L%lu %s",
                 CHNAME[maskBit(uartSrc)], (unsigned)BAUDS[gBaudIx],
                 (unsigned long)gRxLines, st);
    } else
      snprintf(hdr, sizeof hdr, "%s  rx:%u  %s", PNAME[p], (unsigned)gTermLen, st);
  }
  for (h = 0; hdr[h]; h++) ;
  while (h < TERM_COLS) hdr[h++] = ' '; /* pad header so old text is overwritten */
  hdr[h] = 0;
  DispStr(4, 4, GRN, CHAR, (u8 *)hdr);
  for (r = 0; r < TERM_ROWS; r++)
    DispStr(TERM_X0, (u16)(TERM_Y0 + r * 14), GRN, CHAR, (u8 *)grid[r]);
  DispStr(4, 226, GRAY, CHAR, (u8 *)"K1run K2clr hK2exit K3proto hK3src K4baud hK4hex");
}

/* ===================== host export (Control.c DLOG) ======================= *
   Format the LAST on-device decode as text into out[] (<= max bytes). No FatFs
   in this app, so the log rides the control channel; the host writes the file.
   Layout: a header line, an ASCII line (non-printables -> '.'), then a hex line
   with per-byte tag suffix (A=addr N=nak M=miso, data=space).                   */
u16 DecodeLog(char *out, u16 max)
{
  static const char *PN[P_END] = { "UART", "SPI", "I2C" };
  char *d = out, *end = out + (max ? max - 1 : 0);
  u16  i;
  u32  baud = gBaudIx ? BAUDS[gBaudIx] : gAutoBaud;

  if (max < 8) { if (max) out[0] = 0; return 0; }
  d += snprintf(d, (size_t)(end - d), "%s bytes=%u",
                gLastProto < P_END ? PN[gLastProto] : "?", (unsigned)gByteN);
  if (gLastProto == P_UART)
    d += snprintf(d, (size_t)(end - d), " 8N1 baud=%u", (unsigned)baud);
  if (d < end) *d++ = '\n';

  for (i = 0; i < gByteN && d < end; i++)
    *d++ = (gByteVal[i] >= 0x20 && gByteVal[i] < 0x7F) ? (char)gByteVal[i] : '.';
  if (d < end) *d++ = '\n';

  for (i = 0; i < gByteN && d < end - 3; i++) {
    char t = gByteTag[i] == DT_ADDR ? 'A' : gByteTag[i] == DT_NAK ? 'N'
           : gByteTag[i] == DT_MISO ? 'M' : ' ';
    d += snprintf(d, (size_t)(end - d), "%02X%c", gByteVal[i], t);
  }
  if (d < end) *d++ = '\n';
  *d = 0;
  return (u16)(d - out);
}

void DecodeMode(void)
{
  static proto_t proto = P_UART;        /* persist choice across entries */
  static u8 uartSrc = DL_A;             /* default UART line = CH A (analog, thresholded) */
  static u8 view = 1;                   /* default = "shell" terminal (1); hold K4 -> hex grid (0) */
  u16 scroll = 0;
  u8  recap = 1, redraw = 1, live = 0, swallowK4 = 0, swallowK3 = 0;
  u8  termClear = view;                 /* terminal view must wipe the scope screen on entry */
  u8  saveTIM = Menu[TIM].Val;          /* restore the user's time/div on exit */

  /* auto-pick the capture timebase for the active UART rate so the decode page works
     without the user setting time/div by hand (AUTO uses a 100us default at entry).  */
  if (proto == P_UART)
    Menu[TIM].Val = gBaudIx ? PickTimebase(BAUDS[gBaudIx]) : UART_TIM_DEFAULT;

  KeyAct = 0; LongKey = 0;              /* drop the long-press that entered us */
  DecLvlReset();                        /* first capture re-measures the line level */
  while (1) {
    if (LongKey == 2) { LongKey = 0; Beep_mS(20); break; }  /* hold K2 -> exit (tap can't exit) */
    if (LongKey == 3) {                                 /* hold K3 -> cycle UART source A/B/C/D */
      LongKey = 0; swallowK3 = 1; Beep_mS(20);
      if (proto == P_UART) {
        u8 b = (u8)((maskBit(uartSrc) + 1) & 3); uartSrc = (u8)(1u << b);
        DecLvlReset();                                 /* new line -> re-measure level */
        if (view) { TermReset(); termClear = 1; }
        recap = 1;
      }
    }
    if (LongKey == 4) {                                 /* hold K4 -> toggle grid<->shell */
      LongKey = 0; view ^= 1; swallowK4 = 1; scroll = 0; redraw = 1; Beep_mS(20);
      if (view) { TermReset(); termClear = 1; recap = 1; }  /* fresh console on entry */
    }
    if (live)   recap = 1;                              /* free-run: stream frames */
    if (recap) {
      DecRun(proto, uartSrc, live ? 1 : DEC_UART_TRIES);
      if (view) TermAppend();
      if (!live) scroll = 0;
      recap = 0; redraw = 1;
    }
    if (view && live) {                                 /* shell + live = tail newest data */
      u16 tot = TermLines();
      scroll = (tot > TERM_ROWS) ? (u16)(tot - TERM_ROWS) : 0;
    }
    if (redraw) {
      if (view) { TermDraw(proto, uartSrc, scroll, termClear, live); termClear = 0; }
      else      DecDraw(proto, uartSrc, scroll, live);
      redraw = 0;
    }

    u16 act = KeyAct & (Kn_ACTn | ENCDBIT);
    if (act) {
      KeyAct = 0;
      Beep_mS(20);
      if (act & K2_ACTn) {                               /* tap K2 = clear console (exit = HOLD K2) */
        TermReset(); termClear = 1; scroll = 0; redraw = 1;
      }
      if (act & K1_ACTn) { live ^= 1; recap = 1; }       /* toggle live stream (off=1 fresh frame) */
      if (act & K3_ACTn) {                               /* tap K3 = cycle protocol (hold K3 = source) */
        if (swallowK3) swallowK3 = 0;
        else {
          proto = (proto + 1) % P_END;
          if (proto == P_UART)                           /* re-apply UART capture timebase */
            Menu[TIM].Val = gBaudIx ? PickTimebase(BAUDS[gBaudIx]) : UART_TIM_DEFAULT;
          if (view) { TermReset(); termClear = 1; } recap = 1;
        }
      }
      if (act & K4_ACTn) {                               /* baud cycle, unless a hold just consumed K4 */
        if (swallowK4) swallowK4 = 0;
        else if (proto == P_UART) {
          gBaudIx = (u8)((gBaudIx + 1) % NBAUD);
          Menu[TIM].Val = gBaudIx ? PickTimebase(BAUDS[gBaudIx]) : UART_TIM_DEFAULT;
          recap = 1;
        }
      }
      if (act & (ENCD_1p | ENCD_2p)) {                   /* encoder = navigate (scroll/page) */
        if (view) {                                      /* shell: scroll a line down */
          u16 tot = TermLines();
          if (scroll + TERM_ROWS < tot) { scroll++; redraw = 1; }
        } else if (scroll + DEC_COLS * DEC_ROWS < gByteN) {
          scroll += DEC_COLS * DEC_ROWS; redraw = 1;     /* grid page down   */
        }
      }
      if (act & (ENCD_1n | ENCD_2n)) {
        if (view) {                                      /* shell: scroll a line up */
          if (scroll) { scroll--; redraw = 1; }
        } else if (scroll >= DEC_COLS * DEC_ROWS) {
          scroll -= DEC_COLS * DEC_ROWS; redraw = 1;     /* grid page up     */
        }
      }
    }
    Delay_mS(live ? 2 : 20);   /* live: short tick -> minimise the blind gap between stream
                                  windows (keys still latch in the 20 ms SysInt scanner). */
  }

  /* restore the scope screen. The decode grid scribbled text across the WHOLE
     framebuffer (header/hex rows/footer), but DisplayWaveForm only repaints the
     waveform region and the menu redraw only repaints menu cells -- so any decode
     text outside those rects survived ("text left behind"). Wipe the whole screen
     first; the main loop's UpdtMainMenu()+DispSync() (next tick) then fully repaint
     menu + graticule + traces over the clean background. */
  Menu[TIM].Val = saveTIM;                  /* restore the user's time/div */
  Hw.pClrScrn(BLK);
  DisplayWaveForm();
  { u32 i; for (i = 0; i < ITEM_END; i++) Menu[i].Flg |= UPDT; }
}
/********************************* END OF FILE ********************************/
