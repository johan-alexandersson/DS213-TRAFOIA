/********************* DS213 two-fold-scope project addition *******************
  Control.c - host/LLM control hook for the factory oscilloscope.

  Not OEM source. Injects config changes through the factory's OWN path:
  set Menu[Item].Val + flag UPDT, and UpdtMainMenu() calls CtrlUpdate() which
  applies it to hardware and redraws -- exactly what an encoder/keypress does.

  Two ways in, with the same commands: the USB serial port (Serial.c), and
  Transport A', which hides in the USB disk and needs no extra USB interface:
    * Host WRITES a reserved disk sector  -> ControlDiskWrite() captures a command.
    * Host READS  a reserved disk sector  -> ControlDiskRead() returns the result.
  PollControl() (main loop) parses commands and produces responses.

  Command sector  = firmware (SectorAmnt-2). Host LBA = blkcount-3.
  Response sector = firmware (SectorAmnt-3). Host LBA = blkcount-4.
  (firmware reports SectorAmnt as the LAST LBA, so host block count = SectorAmnt+1.)

  Command  (host writes one sector):  "DS213CMD" + ASCII, NUL-terminated:
     SET <idx> <val>   set Menu[idx]=val (idx per Menu.h umenu_itemu)
     GET <idx>         report Menu[idx].Val
     CAP <trk>         snapshot 360 samples of waveform Track[trk] (trk 0..3;
                       0=CH_A/TRCK1, 1=CH_B/TRCK2, 2=TRCK3, 3=TRCK4)
     CAPA              snapshot ALL FOUR tracks in ONE response (4*360 bytes,
                       trk0..3 back-to-back). One round-trip instead of four ->
                       the PC GUI refreshes ~4x faster. (G4 speed-up.)
     FRM <meas>        everything a GUI needs for one screen, in ONE response: all four
                       tracks, every Menu[] value, positions, trigger levels, and with
                       <meas>=1 the measurements of A and B. Also answered part-way
                       through a redraw, so it waits less than the other commands.
     STRM <on> <ms>    serial port only: send every new capture without being asked, at
                       most one per <ms> (0 = no limit). Ends when the port closes.
     REC <psc> <arr> <chans>
                       serial port only: record without gaps, REC alone stops. See
                       Record.h. Also stopped by AUTO, CAL, DDEC, DBIT, STRM 1 and a
                       front-panel long-press.
     SCRN              probe: read 16 LCD GRAM pixels back via LCD_RdBlock/RdPxl
                       and return them as ASCII hex. A unit that doesn't route the
                       LCD RD strobe returns all 0000/FFFF -> a true device-screen
                       screenshot is impossible there and the host reconstruction
                       (Track[]+menu) stays the path. (G4 screenshot feasibility.)
     SROW <y> <x0> <w> <n>
                       read <n> LCD rows (each <w> pixels from x0,y..) back from
                       GRAM as BINARY RGB565, little-endian, row-major, into the
                       ext payload. The host stitches the rows into a PNG -> a TRUE
                       device-screen screenshot. <n> bounded by 2*w*n <= EXT_MAX.
                       Panel pixel order is BGR565 (Draw.h RED=0x001F/BLUE=0xF800),
                       so the host swaps R<->B when converting. (G4 true screenshot.)
     MEAS <ch>         compute the on-screen auto-measurements for an analog channel
                       (ch 0=CH_A, 1=CH_B): Vpp/Vmax/Vmin/Vavg/Vrms + Frq/Cyc/Duty/
                       TwH/TwL, using the factory firmware's own math. Returned as an
                       ASCII "key=valueUNIT" blob so the host reads exactly what the
                       device displays. Independent of the on-screen meter selectors.
     YN <ch> <val>     set track <ch> vertical position Yn[ch] (5..195 px) and re-apply
                       the channel offset. The factory UI keeps this in Yn[] (not a
                       Menu[].Val), so it is NOT reachable via SET -- this is how the
                       host moves a trace on-screen (e.g. centre a DC square).
     VT <ch> <val>     set track <ch> trigger level Vt[ch] (0..255) AND make <ch>
                       the single active trigger source (the hardware triggers on
                       one channel at a time = Menu[V_T].Src). Mirrors the K3-press
                       sync (V_T/TRG/T_0 .Src), so the level you set is the one that
                       actually arms the trigger. Vt[] is kept outside Menu[].Val.
     GDIF <ch> <range> report Diff[ch][range], the per-range zero-offset coefficient
                       (ch 0=A 1=B, range 0..9 = 10mV..10V). Diagnostic for the CAL trim.
     SDIF <ch> <range> <val>
                       set Diff[ch][range]=val (0..1023) and re-apply it live. Lets the
                       host trim a range's baseline to centre with more authority than the
                       on-device CAL knob (which clamps to Menu[CAL] Min/Max). Persist with
                       the normal menu save (K4+K2 / AutoSave).
     CAL               run the factory zero-offset auto-calibration (Correction()):
                       recomputes the per-range Diff[] offsets + Slope[] so the
                       trace baseline stops shifting when V/div changes. Blocking
                       (~15 s); leave the inputs open/grounded. Same as K4+K3.
     AUTO              run one-button AUTO SET (same as a Run/K1 long-press): finds the
                       live channel(s), picks the finest non-clipping V/div, centres
                       each trace, auto-picks the timebase and arms a mid-trace trigger
                       on the strongest. Blocking (a few seconds).
     ZERO              all traces + cursors back to screen centre (Menu/K2 long-press).
     PING              liveness check
     VER               "VER <n>": FW_VERSION from Control.h. Older firmware answers ERR cmd.
  Response (host reads the response sector):
     bytes 0..7   magic "DS213RSP"
     bytes 8..11  u32 little-endian sequence (increments per processed command)
     bytes 12..   ASCII result, NUL-terminated: "OK <idx> <val>" / "VAL <idx> <v>" /
                  "CAP <trk> <len>" / "MEA <ch> <len>" / "PONG" / "ERR"
     bytes 128..  extended payload (<len> bytes from the result line):
                  CAP -> binary, payload[i] = Track[trk + i*4] (Y-pixel 0..200,
                         0xFF = no-data). 128+360 = 488.
                  FRM -> 1920 bytes: 0 tracks as CAPA; 1440 Menu[].Val u16 x26;
                         1492 Menu[].Src x26; 1518 Yn x4; 1522 Vt x4; 1526 LCD
                         redraws per second; 1536 and 1728 MEA text of A and B.
                         Its result line is "FRM <meas> <captures completed>".
                  MEA -> ASCII, NUL-terminated "key=valUNIT ..." measurement string.

  See docs/DESIGN.md (Path FACTORY).
*******************************************************************************/
#include "Sys.h"
#include "Control.h"
#include "Record.h"
#include "Serial.h"
#include "Decode.h"                 /* project: on-device logic/protocol decoder */
#include "Calibrat.h"               /* project: Correction() zero-offset auto-cal  */

#define CONTROL_HOST 1
#define CONTROL_DEMO 0

#define CTRL_MAGIC   "DS213CMD"
#define RSP_MAGIC    "DS213RSP"
#define CMD_MAX      64
#define CAP_LEN      360          /* X_SIZE: one full on-screen channel trace   */
#define CAP_OFF      128          /* byte offset of ext payload in the rsp sector*/
#define EXT_MAX      3200         /* >= 4*CAP_LEN, and ~4 LCD rows for SROW       */

extern vu16 Sec_Cnt;
extern u32  SectorSize, SectorAmnt;
extern u8   Track[];              /* Draw.c: (X_SIZE+1)*4 bytes, Track[trk+x*4]  */

/* Process.c file-scope helpers (no header) used to recompute measurements live. */
extern u8   EffectiveMeasur(u8 CHn, u8 MaxV, u8 MinV);
extern void TimeMeasur(uimenu *MeterT);
extern u16  MaxA, MaxB, MinA, MinB, AvgAB[], Fps;
extern u32  CapSeq;                          /* Process.c: captures completed */
extern u16  DecodeLog(char *out, u16 max);   /* Decode.c: last protocol-decode as text */

#if CONTROL_HOST
static volatile u8  gCmdBuf[CMD_MAX];
static volatile u8  gCmdReady;
static volatile u8  gRspBuf[CMD_MAX];
static volatile u32 gRspSeq;
static volatile u8  __attribute__((aligned(4))) gExtBuf[EXT_MAX];   /* last CAP (binary) or MEAS (ASCII) blob */
static volatile u16 gExtLen;            /* >0 once a CAP/MEAS payload is staged    */

static u32 CmdSectAddr(void) { return (SectorAmnt >= 2) ? (SectorAmnt - 2) * SectorSize : 0xFFFFFFFF; }
static u32 RspSectAddr(void) { return (SectorAmnt >= 3) ? (SectorAmnt - 3) * SectorSize : 0xFFFFFFFE; }

/* --- MSD ISR context: keep short ---------------------------------------- */
int ControlDiskWrite(u8 *pBuf, u32 Addr)
{
  if (!Pop[SPCL].Val)                   return 0;   /* PC link OFF -> plain disk  */
  if (Addr != CmdSectAddr())            return 0;
  if (memcmp(pBuf, CTRL_MAGIC, 8) != 0) return 0;   /* real FS write -> flash */
  if (!gCmdReady) {
    u32 n = 0;
    while (n < CMD_MAX - 1 && pBuf[8 + n]) { gCmdBuf[n] = pBuf[8 + n]; n++; }
    gCmdBuf[n] = 0;
    gCmdReady = 1;
  }
  return 1;                              /* consume: never flash a command */
}

int ControlDiskRead(u8 *pBuf, u32 Addr, u16 n)
{
  if (!Pop[SPCL].Val)        return 0;             /* PC link OFF -> plain disk  */
  if (Addr != RspSectAddr()) return 0;
  u32 i;
  /* Whole words: this runs in the USB interrupt and a byte loop slows the redraw.
     Single volatile accesses, because pBuf may be unaligned. */
  vu32 *w = (vu32 *)pBuf; const vu32 *x = (const vu32 *)gExtBuf;
  u32 ext = (gExtLen && (u32)CAP_OFF + gExtLen <= n) ? (gExtLen + 3) / 4 : 0;
  for (i = 0; i < CAP_OFF / 4; i++) *w++ = 0;
  for (i = 0; i < ext; i++)         *w++ = *x++;             /* CAP/MEAS/... payload */
  for (i += CAP_OFF / 4; i < n / 4u; i++) *w++ = 0;
  for (i = 0; i < 8; i++) pBuf[i] = (u8)RSP_MAGIC[i];
  pBuf[8]  = (u8)(gRspSeq);
  pBuf[9]  = (u8)(gRspSeq >> 8);
  pBuf[10] = (u8)(gRspSeq >> 16);
  pBuf[11] = (u8)(gRspSeq >> 24);
  for (i = 0; i < CMD_MAX - 1 && gRspBuf[i]; i++) pBuf[12 + i] = gRspBuf[i];
  return 1;
}

/* --- main-loop context -------------------------------------------------- */
static void SetRsp(const char *s)
{
  u32 i = 0;
  while (i < CMD_MAX - 1 && s[i]) { gRspBuf[i] = (u8)s[i]; i++; }
  gRspBuf[i] = 0;
  gRspSeq++;
}

static int ParseInt(const char **p)
{
  while (**p == ' ') (*p)++;
  int v = 0, ok = 0;
  while (**p >= '0' && **p <= '9') { v = v * 10 + (**p - '0'); (*p)++; ok = 1; }
  return ok ? v : -1;
}

/* --- on-demand auto-measurement (mirror of Menu.c UpdtMainMenu math) -------
   Tables below are duplicated from Menu.c (file-scope there, not exported).   */
static const u32  cYSCALE[10] =
  { 400, 800, 2000, 4000, 8000, 20000, 40000, 80000, 200000, 400000 };
static const u8   cTK[22] = {1,5,2,1,5,2,1,5,2,1,5,2,1,5,2,1,5,2,1,5,2,1};
static const u8   cTM[22] = {9,8,8,8,7,7,7,6,6,6,5,5,5,4,4,4,3,3,3,2,2,2};
static const u8   cTN[22] = {0,1,1,1,2,2,2,3,3,3,4,4,4,5,5,5,6,6,6,7,7,7};
static const char cVU[4][4] = {"uV","mV","V",""};        /* Int32String_sign  */
static const char cTU[5][4] = {"nS","uS","mS","S",""};   /* Int32String e=3   */
static const char cFU[4][4] = {"Hz","KHz","MHz",""};

#define CLU(i, n)  ((u32)(i) < (u32)(n) ? (u32)(i) : (u32)(n) - 1)

static char *cats(char *d, const char *s) { while (*s) *d++ = *s++; return d; }

/* append "key=<digits><unit> "; digits==0 -> "key=---- " (void/no-signal) */
static char *catkv(char *d, const char *key, const char *digits, const char *unit)
{
  d = cats(d, key); *d++ = '=';
  if (digits) { d = cats(d, digits); d = cats(d, unit); }
  else          d = cats(d, "----");
  *d++ = ' ';
  return d;
}

static int MeasChannel(int ch, char *out, int outsz)
{
  I32STR_RES Num;
  char *d   = out;
  u32 rng   = Menu[ch ? RNB : RNA].Val;
  s32 base  = (rng < 10) ? (s32)cYSCALE[rng] : 0;
  if (Menu[ch ? CPB : CPA].Val >= 3) base *= 10; /* x10 probe (DC10/AC10) -> scale reported V */
  s32 yn    = Yn[ch];
  u8  vmax  = (u8)(ch ? MaxB : MaxA);       /* kept with the trace: the sampler is  */
  u8  vmin  = (u8)(ch ? MinB : MinA);       /* already on the next capture          */
  u8  vavg  = (u8)AvgAB[ch ? 1 : 0];
  u32 vpp   = (vmax > vmin) ? (u32)(vmax - vmin) : 0;
  (void)outsz;

  /* ---- voltages (My in uV; Int32String_sign chooses uV/mV/V) ------------ */
  Int32String_sign(&Num, (vpp < 5) ? 0 : base * (s32)vpp);
  d = catkv(d, "Vpp",  (char *)Num.str, cVU[CLU(Num.decPos, 4)]);
  Int32String_sign(&Num, base * ((s32)vmax - yn));
  d = catkv(d, "Vmax", (char *)Num.str, cVU[CLU(Num.decPos, 4)]);
  Int32String_sign(&Num, base * ((s32)vmin - yn));
  d = catkv(d, "Vmin", (char *)Num.str, cVU[CLU(Num.decPos, 4)]);
  Int32String_sign(&Num, base * ((s32)vavg - yn));
  d = catkv(d, "Vavg", (char *)Num.str, cVU[CLU(Num.decPos, 4)]);
  {
    u8 rms = EffectiveMeasur((u8)ch, vmax, vmin);
    if (rms) { Int32String_sign(&Num, base * (s32)rms);
               d = catkv(d, "Vrms", (char *)Num.str, cVU[CLU(Num.decPos, 4)]); }
    else       d = catkv(d, "Vrms", 0, "");
  }

  /* ---- time/freq: recompute pulse widths for THIS channel --------------- */
  { uimenu tmp; tmp.Src = (u8)ch;
    if (ch) { MaxB = vmax; MinB = vmin; } else { MaxA = vmax; MinA = vmin; }
    TimeMeasur(&tmp); }
  {
    u32 Ts  = Menu[TIM].Val;
    u64 Fx  = Power(10, cTN[Ts]);
    u64 Tx  = Power(10, cTM[Ts]);
    u32 TwH = (vpp < 5) ? 0 : MeasT[ch][PTWH];
    u32 TwL = (vpp < 5) ? 0 : MeasT[ch][PTWL];
    u32 sum = TwH + TwL;
    u64 mxF = sum ? Fx * 30 / cTK[Ts] / sum : 0;            /* Frqn */
    u64 mxC = sum ? Tx * cTK[Ts] * sum / 30 : 0;            /* Cycl */
    u64 mxH = (u64)Tx * cTK[Ts] * TwH / 30;                 /* TwH  */
    u64 mxL = (u64)Tx * cTK[Ts] * TwL / 30;                 /* TwL  */
    u32 duty = sum ? (100 * TwH / sum) : 0;
    char db[8];
    if (mxF) { Int32String(&Num, (u32)mxF, 3); d = catkv(d, "Frq",  (char *)Num.str, cFU[CLU(Num.decPos, 4)]); }
    else        d = catkv(d, "Frq", 0, "");
    if (mxC) { Int32String(&Num, (u32)mxC, 3); d = catkv(d, "Cyc",  (char *)Num.str, cTU[CLU(Num.decPos, 5)]); }
    else        d = catkv(d, "Cyc", 0, "");
    if (sum) { snprintf(db, sizeof db, "%u", (unsigned)duty); d = catkv(d, "Duty", db, "%"); }
    else        d = catkv(d, "Duty", 0, "");
    if (mxH) { Int32String(&Num, (u32)mxH, 3); d = catkv(d, "TwH",  (char *)Num.str, cTU[CLU(Num.decPos, 5)]); }
    else        d = catkv(d, "TwH", 0, "");
    if (mxL) { Int32String(&Num, (u32)mxL, 3); d = catkv(d, "TwL",  (char *)Num.str, cTU[CLU(Num.decPos, 5)]); }
    else        d = catkv(d, "TwL", 0, "");
  }
  *d = 0;
  return (int)(d - out);
}

static void AutoSet(void);              /* defined below: one-button auto V/div+time/div+pos */
static void ResetChannels(void);        /* defined below: zero all traces + cursors          */

/* Everything a GUI needs for one screen; layout at the top of this file. */
void SettingsFill(u8 *d)
{
  u32 i;
  for (i = 0; i < ITEM_END; i++) {
    d[2 * i] = (u8)Menu[i].Val; d[1 + 2 * i] = (u8)(Menu[i].Val >> 8);
    d[52 + i] = Menu[i].Src;
  }
  for (i = 0; i < 4; i++) { d[78 + i] = (u8)Yn[i]; d[82 + i] = (u8)Vt[i]; }
  d[86] = (u8)Fps;
}
void FrameFill(u8 *d, int meas)
{
  u32 i, t;
  for (i = 0; i < CAP_LEN; i++)
    for (t = 0; t < 4; t++) d[t * CAP_LEN + i] = Track[t + i * 4];
  memset(d + 4 * CAP_LEN, 0, FRM_LEN - 4 * CAP_LEN);
  SettingsFill(d + 4 * CAP_LEN);
  if (meas) { MeasChannel(0, (char *)d + 1536, 192); MeasChannel(1, (char *)d + 1728, 192); }
}
static void FrameReply(const char *cmd)
{
  const char *p = cmd + 3; int meas = ParseInt(&p) == 1; char rsp[CMD_MAX];
  FrameFill((u8 *)gExtBuf, meas); gExtLen = FRM_LEN;
  snprintf(rsp, sizeof rsp, "FRM %d %lu", meas, (unsigned long)CapSeq);
  SetRsp(rsp);
}
void PollFrame(void)
{
  if (gCmdReady && Pop[SPCL].Val && !SerialReplyBusy() && memcmp((const char *)gCmdBuf, "FRM", 3) == 0) {
    FrameReply((const char *)gCmdBuf); gCmdReady = 0;
  }
  SerialStream();
}

static void ApplyCommand(const char *cmd)
{
  char rsp[CMD_MAX];
  if (!memcmp(cmd, "AUTO", 4) || !memcmp(cmd, "DDEC", 4) || !memcmp(cmd, "DBIT", 4) || !memcmp(cmd, "STRM 1", 6))
    RecordStop();                                      /* these need the sampler */
  if (cmd[0] == 'S' && cmd[1] == 'E' && cmd[2] == 'T') {
    const char *p = cmd + 3;
    int idx = ParseInt(&p), val = ParseInt(&p);
    if (idx >= 0 && idx < ITEM_END && val >= 0) {
      if (Menu[idx].Max != Menu[idx].Min) {
        if (val < Menu[idx].Min) val = Menu[idx].Min;
        if (val > Menu[idx].Max) val = Menu[idx].Max;
      }
      Menu[idx].Val  = (u16)val;
      Menu[idx].Flg |= UPDT;
      snprintf(rsp, sizeof rsp, "OK %d %d", idx, val);
    } else snprintf(rsp, sizeof rsp, "ERR set");
    SetRsp(rsp);
  } else if (cmd[0] == 'G' && cmd[1] == 'E' && cmd[2] == 'T') {
    const char *p = cmd + 3;
    int idx = ParseInt(&p);
    if (idx >= 0 && idx < ITEM_END) snprintf(rsp, sizeof rsp, "VAL %d %d", idx, Menu[idx].Val);
    else                            snprintf(rsp, sizeof rsp, "ERR get");
    SetRsp(rsp);
  } else if (cmd[0] == 'C' && cmd[1] == 'A' && cmd[2] == 'P' && cmd[3] == 'A') {
    u32 t, i;                                     /* all four tracks, one reply */
    for (t = 0; t < 4; t++)
      for (i = 0; i < CAP_LEN; i++)
        gExtBuf[t * CAP_LEN + i] = Track[t + i * 4];
    gExtLen = (u16)(4 * CAP_LEN);
    snprintf(rsp, sizeof rsp, "CPA 4 %d", 4 * CAP_LEN);
    SetRsp(rsp);
  } else if (cmd[0] == 'C' && cmd[1] == 'A' && cmd[2] == 'P') {
    const char *p = cmd + 3;
    int trk = ParseInt(&p);
    if (trk >= 0 && trk < 4) {
      u32 i;
      for (i = 0; i < CAP_LEN; i++) gExtBuf[i] = Track[trk + i * 4];
      gExtLen = CAP_LEN;
      snprintf(rsp, sizeof rsp, "CAP %d %d", trk, CAP_LEN);
    } else snprintf(rsp, sizeof rsp, "ERR cap");
    SetRsp(rsp);
  } else if (cmd[0] == 'S' && cmd[1] == 'C' && cmd[2] == 'R' && cmd[3] == 'N') {
    /* GRAM read-back probe: does this unit's LCD return pixels on RD? Read a
       16-pixel horizontal window from the middle of the trace area and return
       it as ASCII hex RGB565. All 0000 or all FFFF => RD strobe not usable. */
    char *d = (char *)gExtBuf;
    u16 x0 = MIN_X, y0 = (u16)(MIN_Y + Y_SIZE / 2);
    int k;
    LCD_RdBlock(x0, y0, (u16)(x0 + 15), y0);
    (void)RdPxl();                                /* discard 1st (controller quirk) */
    for (k = 0; k < 16; k++) {
      u16 px = RdPxl();
      d += snprintf(d, 8, "%04X ", px);
    }
    *d = 0;
    gExtLen = (u16)((u8 *)d - gExtBuf);
    snprintf(rsp, sizeof rsp, "SCR 16 %d", (int)gExtLen);
    SetRsp(rsp);
  } else if (cmd[0] == 'S' && cmd[1] == 'R' && cmd[2] == 'O' && cmd[3] == 'W') {
    const char *p = cmd + 4;                      /* SROW <y> <x0> <w> <n> */
    int y = ParseInt(&p), x0 = ParseInt(&p), w = ParseInt(&p), n = ParseInt(&p);
    if (n <= 0) n = 1;
    if (y >= 0 && x0 >= 0 && w > 0 && (u32)(2 * w * n) <= EXT_MAX) {
      u32 i, row;
      u8 *d = (u8 *)gExtBuf;
      for (row = 0; row < (u32)n; row++) {
        LCD_RdBlock((u16)x0, (u16)(y + row), (u16)(x0 + w - 1), (u16)(y + row));
        (void)RdPxl();                            /* discard 1st (controller quirk) */
        for (i = 0; i < (u32)w; i++) {
          u16 px = RdPxl();
          *d++ = (u8)px; *d++ = (u8)(px >> 8);     /* little-endian RGB565 */
        }
      }
      gExtLen = (u16)(2 * w * n);
      snprintf(rsp, sizeof rsp, "SRW %d %d %d", y, w, n);
    } else snprintf(rsp, sizeof rsp, "ERR srow");
    SetRsp(rsp);
  } else if (cmd[0] == 'M' && cmd[1] == 'E' && cmd[2] == 'A' && cmd[3] == 'S') {
    const char *p = cmd + 4;
    int ch = ParseInt(&p);
    if (ch == 0 || ch == 1) {
      int len = MeasChannel(ch, (char *)gExtBuf, EXT_MAX);
      gExtLen = (u16)len;
      snprintf(rsp, sizeof rsp, "MEA %d %d", ch, len);
    } else snprintf(rsp, sizeof rsp, "ERR meas");
    SetRsp(rsp);
  } else if (cmd[0] == 'Y' && cmd[1] == 'N') {       /* YN <ch> <val> position */
    const char *p = cmd + 2;
    int ch = ParseInt(&p), val = ParseInt(&p);
    if (ch >= 0 && ch < 4 && val >= 5 && val <= 195) {
      Yn[ch] = (u16)val;
      Menu[YNP].Flg |= UPDT;            /* CtrlUpdate(YNP) re-applies the offset */
      snprintf(rsp, sizeof rsp, "OK YN %d %d", ch, val);
    } else snprintf(rsp, sizeof rsp, "ERR yn");
    SetRsp(rsp);
  } else if (cmd[0] == 'V' && cmd[1] == 'T') {       /* VT <ch> <val> level + select src */
    const char *p = cmd + 2;
    int ch = ParseInt(&p), val = ParseInt(&p);
    if (ch >= 0 && ch < 4 && val >= 0 && val <= 255) {
      Vt[ch] = (u16)val;
      /* The trigger arms on ONE channel = Menu[V_T].Src. Select <ch> as that
         source (mirror the K3-press sync of V_T/TRG/T_0) so the level just set is
         the one that triggers. CtrlUpdate(V_T) writes both TRIG_VOLT regs and its
         tail re-runs SetTriggTyp(TRG, Menu[V_T].Src) -> re-arms on <ch>. */
      Menu[V_T].Src = (u8)ch; Menu[V_T].Flg |= UPDT;
      Menu[TRG].Src = (u8)ch; Menu[TRG].Flg |= UPDT;
      Menu[T_0].Src = (u8)ch; Menu[T_0].Flg |= UPDT;
      snprintf(rsp, sizeof rsp, "OK VT %d %d", ch, val);
    } else snprintf(rsp, sizeof rsp, "ERR vt");
    SetRsp(rsp);
  } else if (cmd[0] == 'G' && cmd[1] == 'D' && cmd[2] == 'I' && cmd[3] == 'F') {
    const char *p = cmd + 4;                      /* GDIF <ch> <range> -> Diff[ch][range] */
    int ch = ParseInt(&p), rng = ParseInt(&p);
    if (ch >= 0 && ch < 2 && rng >= 0 && rng < 10)
      snprintf(rsp, sizeof rsp, "DIF %d %d %d", ch, rng, Diff[ch][rng]);
    else snprintf(rsp, sizeof rsp, "ERR gdif");
    SetRsp(rsp);
  } else if (cmd[0] == 'S' && cmd[1] == 'D' && cmd[2] == 'I' && cmd[3] == 'F') {
    const char *p = cmd + 4;                      /* SDIF <ch> <range> <val> set Diff[ch][range] */
    int ch = ParseInt(&p), rng = ParseInt(&p), val = ParseInt(&p);
    if (ch >= 0 && ch < 2 && rng >= 0 && rng < 10 && val >= 0 && val <= 1023) {
      Diff[ch][rng] = (u16)val;                   /* per-range zero-offset coefficient */
      Menu[(ch == 0) ? RNA : RNB].Flg |= UPDT;    /* re-apply range+offset so it goes live */
      snprintf(rsp, sizeof rsp, "OK DIF %d %d %d", ch, rng, val);
    } else snprintf(rsp, sizeof rsp, "ERR sdif");
    SetRsp(rsp);
  } else if (cmd[0] == 'C' && cmd[1] == 'A' && cmd[2] == 'L') {
    /* Run the factory zero-offset auto-calibration (Correction()): recomputes the
       per-range Diff[] offsets + Slope[] so the baseline no longer shifts when the
       V/div range changes. Blocking (~15 s, like AutoSet/Correction) -- the main
       loop is paused while it runs and the reply is set once it returns. Same
       routine as the front-panel K4+K3 combo. Leave the inputs open/grounded. */
    Correction();
    SetRsp("OK CAL");
  } else if (cmd[0] == 'D' && cmd[1] == 'L' && cmd[2] == 'O' && cmd[3] == 'G') {
    /* export the last on-device protocol decode (UART/SPI/I2C bytes) as text.
       Modal DecodeMode() leaves its byte store intact on exit, so the host can
       fetch + save the log after decoding. No FatFs here -> host writes the file. */
    int len = DecodeLog((char *)gExtBuf, EXT_MAX);
    gExtLen = (u16)len;
    snprintf(rsp, sizeof rsp, "DLOG %d", len);
    SetRsp(rsp);
  } else if (cmd[0] == 'D' && cmd[1] == 'B' && cmd[2] == 'I' && cmd[3] == 'T') {
    /* DBIT <ch> -- debug: one fresh logic acquisition, return that channel's RAW
       pre-threshold analog bytes (ch 0=A 1=B) so the host sees exactly what the
       on-device thresholder sees and can reproduce the bit-slicing off-device. */
    const char *p = cmd + 4;
    int ch = ParseInt(&p);
    if (ch == 0 || ch == 1) {
      u16 n = CaptureAnalog((u8)ch, (u8 *)gExtBuf, EXT_MAX);
      gExtLen = n;
      snprintf(rsp, sizeof rsp, "DBT %d %u %u %u", ch, (unsigned)n,
               (unsigned)gDbgLo[ch], (unsigned)gDbgHi[ch]);
    } else snprintf(rsp, sizeof rsp, "ERR dbit");
    SetRsp(rsp);
  } else if (cmd[0] == 'D' && cmd[1] == 'D' && cmd[2] == 'E' && cmd[3] == 'C') {
    /* DDEC <proto> <baudIx> <src> -- debug: run one decode off the front panel
       (proto 0=UART 1=SPI 2=I2C, baudIx index into AUTO/9600.., src 0=A..3=D) and
       return the decoded data bytes raw, so the algorithm can be iterated over USB. */
    const char *p = cmd + 4;
    int proto = ParseInt(&p), baudIx = ParseInt(&p), src = ParseInt(&p);
    u16 nb = DecodeOnce((u8)proto, (u8)baudIx, (u8)src);
    u16 n  = DecodeRaw((u8 *)gExtBuf, EXT_MAX);
    gExtLen = n;
    (void)nb;
    snprintf(rsp, sizeof rsp, "DDC %u %u", (unsigned)n, (unsigned)DecodeBaud());
    SetRsp(rsp);
  } else if (cmd[0] == 'T' && cmd[1] == 'B' && cmd[2] == 'U' && cmd[3] == 'F') {
    /* TBUF -- dump the shell terminal's accumulated text (persists after the decode
       modal exits) so the on-screen console is inspectable over USB. */
    u16 n = TermBuffer((u8 *)gExtBuf, EXT_MAX);
    gExtLen = n;
    snprintf(rsp, sizeof rsp, "TBF %u", (unsigned)n);
    SetRsp(rsp);
  } else if (cmd[0] == 'R' && cmd[1] == 'S' && cmd[2] == 'T') {
    /* RST -- warm-reboot the running app (NVIC system reset). Reboots into the APP,
       NOT DFU (the bootloader gates DFU on the physical Pause-at-power-on, so it
       can't be entered from software). No reply: the device resets immediately, so
       the host should fire-and-forget then re-PING. Persist settings first. */
    { extern u8 SaveParam(void); SaveParam(); }
    NVIC_SystemReset();
    /* not reached */
  } else if (cmd[0] == 'A' && cmd[1] == 'U' && cmd[2] == 'T' && cmd[3] == 'O') {
    /* AUTO -- run the one-button auto set (same routine as a Run long-press):
       finds the live channel(s), picks the finest non-clipping V/div, centres each
       trace, arms a mid-trace trigger on the strongest AND auto-picks the timebase.
       Blocking (a few seconds, like CAL); the reply is set once it returns. */
    AutoSet();
    SetRsp("OK AUTO");
  } else if (cmd[0] == 'Z' && cmd[1] == 'E' && cmd[2] == 'R' && cmd[3] == 'O') {
    /* ZERO -- all traces + cursors back to screen centre (Menu long-press). */
    ResetChannels();
    SetRsp("OK ZERO");
  } else if (memcmp(cmd, "REC", 3) == 0) {
    SetRsp(RecordCommand(cmd + 3) ? "OK REC" : "ERR rec");
  } else if (memcmp(cmd, "STRM", 4) == 0) {
    const char *p = cmd + 4; int on = ParseInt(&p), ms = ParseInt(&p);
    SerialStreamSet(on == 1, ms > 0 ? (u32)ms : 0);
    snprintf(rsp, sizeof rsp, "OK STRM %d %d", on == 1, ms > 0 ? ms : 0); SetRsp(rsp);
  } else if (memcmp(cmd, "FRM", 3) == 0) {
    FrameReply(cmd);
  } else if (cmd[0] == 'P' && cmd[1] == 'I' && cmd[2] == 'N' && cmd[3] == 'G') {
    SetRsp("PONG");
  } else if (memcmp(cmd, "VER", 3) == 0) {
    snprintf(rsp, sizeof rsp, "VER %d", FW_VERSION); SetRsp(rsp);
  } else {
    SetRsp("ERR cmd");
  }
}
#else
int ControlDiskWrite(u8 *pBuf, u32 Addr)           { (void)pBuf;(void)Addr; return 0; }
int ControlDiskRead (u8 *pBuf, u32 Addr, u16 n)    { (void)pBuf;(void)Addr;(void)n; return 0; }
void PollFrame(void)                               {}
#endif

/* --- project: firmware one-button AUTO SET + zero-all (long-press) ---------
   Driven from the front panel, no host needed:
     * hold K1 (Run) ~0.7 s  -> AutoSet(): find the live channel(s), pick the
       finest V/div that keeps the whole swing on-screen, centre each trace so
       no edge is clipped, and arm a mid-screen rising trigger on the strongest.
       A short K1 tap while it runs cancels; it gives up after a few seconds if
       there is no signal.
     * hold K2 (Menu) ~0.7 s -> ResetChannels(): all tracks back to the screen
       centre (zero point).
   Runs blocking (like the factory Correction()/save): uses CtrlUpdate() to drive
   hardware directly and FPGA_ByteRd() for live min/max, so it needs no draw loop.
   (Auto-timebase is intentionally left out -- the period math reads the drawn
   Track[], which does not refresh while this blocks; range+centre+trigger here,
   timebase via the host autoset or the encoder.) */
extern void CtrlUpdate(u8 Item);
extern void RowPosi(u16 x, u16 y);
extern void AddStr(u8 ColorNo, u8 Mode, u8 *Str);
extern void SmplStart(void);
extern u8   FPGA_CtrlRW(u8 Dev, u8 Cmd);
extern u8   WaveFormExtract(u16 Xposi);   /* Process.c: FPGA buffer -> Track[] (no header) */

#define AUTO_SWING_MAX 176        /* px: full swing ceiling (Y_SIZE=200, ~12px margin
                                     each side from a centred trace) -- finer than this
                                     would clip                                       */
#define AUTO_SWING_MIN   6        /* px: a real swing (noise-reject above r>=2)   */
#define AUTO_SWING_OK   150       /* px: LARGEST on-screen fill that still clears the
                                     edges -> stop going finer. Pushed up from 60 so
                                     AUTO picks the finest V/div that fills the screen
                                     (the user asked for the biggest non-clipping scale),
                                     not merely the first range that shows a trace.   */
/* auto-timebase: stretch the primary channel's period to a good slice of the 360px
   screen. Target ~2-4 visible cycles -> a cycle should span this px band. */
#define AUTO_CYC_MIN    80        /* px: cycle narrower than this -> too many cycles
                                     cramped, go to a FASTER timebase (TIM index +1) */
#define AUTO_CYC_MAX   220        /* px: cycle wider than this -> <2 cycles, go SLOWER */
#define AUTO_TIM_STEPS  16        /* hard cap on timebase search steps. Must cover the
                                     full walk from the 1mS detect default (TIM idx 9) to
                                     the fastest 100nS (idx 21) = 12 steps, else a >100kHz
                                     signal stalls mid-walk (e.g. a 1MHz square framed 23
                                     cycles, stuck at 2uS). 16 leaves slack for back-off.  */
#define AUTO_AC_mS     900        /* one-time AC-coupling baseline settle. 400 ms was
                                     too short on a cold DC->AC switch: the high-pass
                                     cap was still charging, so the first pass read a
                                     small swing and picked too coarse a range (signal
                                     showed but tiny); a 2nd AutoSet then worked. ~900
                                     ms lets the baseline settle on the first attempt. */
#define AUTO_DET_TIM     9        /* 1mS/div during detect: ScrnF comes quickly   */
#define AUTO_TIMEOUT_S  12        /* hard cap on the whole search. Was 6, too tight
                                     once the auto-timebase sweep was added on top of
                                     the V/div sweep + AC settle -- a 6 s cap fired
                                     mid-run, so AUTO sometimes finished uncentered or
                                     on the detect timebase. 12 s covers the full search
                                     (still well under the CAL/Correction budget).     */

static u16 gAutoT0;               /* Sec_Cnt at AutoSet start (timeout reference) */
static u8  gAutoStop;             /* set by a cancel tap or timeout              */

/* set a menu item AND flag it so the on-screen indicator stays in sync (the
   missing UPDT was why RUN/range/coupling on screen lagged the real state). */
static void AutoItem(u8 item, u16 val)
{
  Menu[item].Val  = val;
  Menu[item].Flg |= UPDT;
  CtrlUpdate(item);
}

static void AutoMsg(const char *s, u8 color)
{
  RowPosi(Menu[TM2].X0, Menu[TM2].Y0);
  AddStr(color, CHAR, (u8 *)s);
  Menu[TM2].Flg |= UPDT;                  /* meter redraws over it next loop */
}

/* one FRESH capture, then the live min/max. VMAX/VMIN are only valid after a
   capture completes (ScrnF) and the factory re-arms via SmplStart() from the
   draw loop -- which does not run while we block, so we must re-arm and wait
   here. Without this the reads are stale and AutoSet never sees the signal.

   The caller changes the analog gain (SetRange via AutoItem) immediately before
   this, and the first frame(s) after a gain change are contaminated by the old gain
   (analog settle + the frame already in flight), so a single read under-reads the
   swing. That made the V/div sweep mis-judge: one contaminated under-read looked
   like an over-range "fold" and stopped the sweep early on a too-coarse range. So:
   take SETTLE frames to flush the gain change, then ACCUMULATE the widest min/max
   over several more frames -- a clean periodic signal reads a stable peak-peak, and
   the widest-of-N rejects a transient under-read without over-reading. */
#define AUTO_MM_SETTLE 2
#define AUTO_MM_ACCUM  3
static void AutoMinMax(u8 ch, u8 *mn, u8 *mx)
{
  u16 i, pass; u8 dev = ch ? B_D_CH : A_C_CH, lo = 255, hi = 0;
  for (pass = 0; pass < AUTO_MM_SETTLE + AUTO_MM_ACCUM; pass++) {
    SmplStart();                                  /* begin a new acquisition */
    Delay_mS(3);                                  /* let ScrnF deassert      */
    for (i = 0; i < 150; i++) {                    /* wait for screen-full    */
      if ((FPGA_CtrlRW(CH_A, SMPL_ST) | FPGA_CtrlRW(CH_B, SMPL_ST)) & SCRNF) break;
      Delay_mS(1);
    }
    if (pass >= AUTO_MM_SETTLE) {                   /* accumulate once the gain has settled */
      u8 a = FPGA_ByteRd(dev, VMIN), b = FPGA_ByteRd(dev, VMAX);
      if (a < lo) lo = a;
      if (b > hi) hi = b;
    }
  }
  *mn = lo; *mx = hi;
}

static int AutoCancelled(void);                   /* defined below; used by AutoTimebase */

/* One fresh capture, extracted into Track[] at the CURRENT timebase, then measure
   channel <ch>'s cycle width in screen pixels (MeasT[ch][CYCL]). Returns px, 0 = no
   clear period found. This is the auto-timebase probe: TimeMeasur() reads the drawn
   Track[], which the paused draw loop won't refresh while AutoSet blocks, so we drive
   the capture + WaveFormExtract ourselves (mirrors AutoMinMax). MaxA/MinA (or B) must
   be set first -- TimeMeasur derives its slice threshold from them. */
static int AutoCycle(u8 ch)
{
  u16 i; u8 mx, mn;
  SmplStart();
  Delay_mS(3);
  for (i = 0; i < 150; i++) {
    if ((FPGA_CtrlRW(CH_A, SMPL_ST) | FPGA_CtrlRW(CH_B, SMPL_ST)) & SCRNF) break;
    Delay_mS(1);
  }
  WaveFormExtract(0);                              /* FPGA buffer -> Track[] at this TIM */
  mx = FPGA_ByteRd(ch ? B_D_CH : A_C_CH, VMAX);
  mn = FPGA_ByteRd(ch ? B_D_CH : A_C_CH, VMIN);
  if (ch) { MaxB = mx; MinB = mn; } else { MaxA = mx; MinA = mn; }
  { uimenu tmp; tmp.Src = (u8)ch; TimeMeasur(&tmp); }
  return (int)MeasT[ch][CYCL];
}

/* Step the timebase until the primary channel's period frames nicely (~2-4 cycles
   on the 360px screen). A FASTER timebase (higher TIM index) widens each cycle in
   pixels, a SLOWER one narrows it. Leaves TIM on the chosen value. */
static void AutoTimebase(u8 ch)
{
  int step, blanks = 0, framed = 0;
  u8 entry = (u8)Menu[TIM].Val, tim = entry;
  for (step = 0; step < AUTO_TIM_STEPS; step++) {
    int cyc;
    if (AutoCancelled()) return;
    cyc = AutoCycle(ch);
    if (cyc <= 0) {
      /* No full period framed -> fewer than ~2 cycles fit (TimeMeasur needs two
         same-phase crossings to report). The period is wider than the window, so
         go SLOWER to pull more cycles in until one becomes measurable. If it never
         frames (genuinely aperiodic, e.g. a UART line) restore the entry timebase. */
      if (tim > 0 && ++blanks <= 4) { tim--; AutoItem(TIM, tim); continue; }
      if (!framed) AutoItem(TIM, entry);
      return;
    }
    framed = 1; blanks = 0;
    if      (cyc < AUTO_CYC_MIN && tim < 21) { tim++; AutoItem(TIM, tim); }
    else if (cyc > AUTO_CYC_MAX && tim > 0)  { tim--; AutoItem(TIM, tim); }
    else return;                                   /* framed nicely -> done */
  }
}

/* a fresh K1 tap (or the timeout) while AUTO runs = cancel. The starting hold
   was already consumed, so any new K1 press is a deliberate stop. */
static int AutoCancelled(void)
{
  if (KeyAct & K1_ACTn) { KeyAct &= ~K1_ACTn; gAutoStop = 1; }
  if ((u16)(Sec_Cnt - gAutoT0) >= AUTO_TIMEOUT_S) gAutoStop = 1;
  return gAutoStop;
}

/* Pick the V/div that fills the screen most WITHOUT clipping, robust to the over-range
   collapse. Sweep coarse->fine while tracking the CALIBRATED peak-peak (raw swing x the
   per-range uV/count scale, cYSCALE[]): the coarsest range never over-ranges, so it
   anchors the true amplitude `ref`; each finer range that still reads ~ref (and whose
   raw swing fits the screen) is a bigger, still-valid fill, so take it; the first finer
   range whose calibrated Vpp FOLDS well below ref is over-ranged -> stop and keep the
   last valid one. (Raw swing alone is NOT enough -- an over-ranged range can fold to a
   near-full swing, e.g. a 3Vpp input read 127px at 20mV/div; only the calibrated voltage
   exposes the fold. See the vdiv-overrange-collapse note.) Returns final swing px, 0=none. */
static int AutoScaleCh(u8 ch)
{
  u8 rnit = ch ? RNB : RNA, mn, mx, sw;
  int r, bestR = -1;
  u32 ref = 0;                                       /* true amplitude estimate (uV) */
  for (r = 9; r >= 0; r--) {
    u32 vpp;
    if (AutoCancelled()) return 0;
    AutoItem(rnit, (u8)r);
    AutoMinMax(ch, &mn, &mx);
    sw  = (u8)(mx - mn);
    vpp = (u32)sw * cYSCALE[r];                       /* calibrated peak-peak (uV) */
    if (bestR < 0) {                                  /* anchor on the coarsest real swing */
      if (sw >= AUTO_SWING_MIN) { ref = vpp; bestR = r; }
      continue;
    }
    if (sw > AUTO_SWING_MAX) break;                   /* finer rails/clips -> stop      */
    if ((vpp << 1) < ref) break;                      /* Vpp HALVED -> hard over-range fold.
                                                         (Only a real fold collapses this far,
                                                         e.g. 0.1V vs 3V; a transient under-read
                                                         on a valid range stays well above half,
                                                         so it won't false-trip the sweep.)     */
    if (vpp > ref) ref = vpp;                         /* refine as resolution improves  */
    bestR = r;                                        /* still reads true -> finer fill */
    if (sw >= AUTO_SWING_OK) break;                   /* big fill already -> good enough */
  }
  if (bestR < 0) return 0;
  AutoItem(rnit, (u8)bestR);
  /* centre the swing midpoint on screen so neither peak is clipped */
  { u8 a, b; s32 mid, yn;
    AutoMinMax(ch, &a, &b);
    mid = ((s32)b + (s32)a) / 2;
    yn  = (s32)Yn[ch] + (Y_SIZE / 2 - mid);          /* Yn<->px slope ~1 */
    if (yn < 5) yn = 5;
    if (yn > 195) yn = 195;
    Yn[ch] = (u16)yn;
    Menu[YNP].Flg |= UPDT; CtrlUpdate(YNP);
    AutoMinMax(ch, &a, &b);
    return (int)(u8)(b - a);
  }
}

static void AutoSet(void)
{
  int swA, swB; u8 prim, mn, mx; s32 mid;
  u8 oCPA = Menu[CPA].Val, oCPB = Menu[CPB].Val;
  u8 oRNA = Menu[RNA].Val, oRNB = Menu[RNB].Val, oTIM = Menu[TIM].Val;

  gAutoT0 = Sec_Cnt; gAutoStop = 0;
  AutoMsg(" AUTO...    ", TXT2C);
  AutoItem(RUN, SMPL);                              /* free-running */
  Menu[SYN].Val = 0; Menu[SYN].Flg |= UPDT;         /* AUTO sync */
  AutoItem(TRG, 1);                                 /* RISE */
  AutoItem(CPA, 2); AutoItem(CPB, 2);               /* AC both channels */
  Delay_mS(AUTO_AC_mS);                             /* AC baseline settle (once) */
  AutoItem(TIM, AUTO_DET_TIM);                      /* quick ScrnF while detecting */

  swA = AutoScaleCh(0);
  swB = AutoScaleCh(1);

  if (gAutoStop) {                                  /* cancelled / timed out: undo */
    AutoItem(CPA, oCPA); AutoItem(CPB, oCPB);
    AutoItem(RNA, oRNA); AutoItem(RNB, oRNB); AutoItem(TIM, oTIM);
    AutoMsg(" AUTO stop  ", WARNG); Delay_mS(800); return;
  }
  if (swA <= 0 && swB <= 0) {                        /* nothing found: undo */
    AutoItem(CPA, oCPA); AutoItem(CPB, oCPB);
    AutoItem(RNA, oRNA); AutoItem(RNB, oRNB); AutoItem(TIM, oTIM);
    AutoMsg(" AUTO none  ", WARNG); Delay_mS(1000); return;
  }
  /* restore (don't disturb) any channel that had no signal */
  if (swA <= 0) { AutoItem(CPA, oCPA); AutoItem(RNA, oRNA); }
  if (swB <= 0) { AutoItem(CPB, oCPB); AutoItem(RNB, oRNB); }

  prim = (swB > swA) ? 1 : 0;                        /* trigger on the stronger ch */
  AutoMinMax(prim, &mn, &mx);
  mid = ((s32)mx + (s32)mn) / 2;
  Vt[prim] = (u16)mid;                               /* arm at the trace mid */
  Menu[V_T].Val = (u16)(mid < 5 ? 5 : (mid > 195 ? 195 : mid));
  Menu[V_T].Src = prim; Menu[V_T].Flg |= UPDT; CtrlUpdate(V_T);
  Menu[TRG].Src = prim; CtrlUpdate(TRG);
  Menu[T_0].Src = prim; Menu[T_0].Flg |= UPDT;

  AutoTimebase(prim);                                /* auto V/div done -> now auto time/div */
  (void)oTIM;                                        /* timebase is auto-picked, not restored */

  AutoMsg(" AUTO OK    ", TXT2C);
}

static void ResetChannels(void)           /* all tracks + cursors to default */
{
  u8 i;
  AutoMsg(" ZERO       ", TXT2C);
  for (i = 0; i < 4; i++) { Yn[i] = Y_SIZE / 2; Vt[i] = 128; }
  Menu[YNP].Flg |= UPDT; CtrlUpdate(YNP);
  Menu[V_T].Flg |= UPDT; CtrlUpdate(V_T);
  AutoItem(V_1, Y_SIZE / 2 + 12);          /* V cursors straddle the screen middle */
  AutoItem(V_2, Y_SIZE / 2 - 13);          /* (100 +/-, factory 25px gap kept visible) */
  AutoItem(T_1,  90); AutoItem(T_2, 120);  /* T cursors -> factory default cols */
  AutoMsg(" ZERO OK    ", TXT2C); Delay_mS(700);
}

void PollControl(void)
{
  GenTick();                                        /* project: noise refill / sweep step */
  if (LongKey) {                                    /* project: front-panel long-press */
    u8 k = LongKey; LongKey = 0; RecordStop();
    if      (k == 1) AutoSet();                      /* hold Run  -> auto set    */
    else if (k == 2) ResetChannels();                /* hold Menu -> zero all    */
    else if (k == 3) DecodeMode();                   /* hold Ch   -> logic decode*/
  }
#if CONTROL_HOST
  if (!Pop[SPCL].Val) { gCmdReady = 0; SerialLineDone(); return; }   /* PC link OFF -> ignore host */
  SerialPoll();
  if (!SerialReplyBusy()) {                        /* a serial reply is sent straight from gExtBuf */
    const char *line;
    if (gCmdReady) { ApplyCommand((const char *)gCmdBuf); gCmdReady = 0; }
    else if ((line = SerialLine()) != 0) {
      gExtLen = 0; ApplyCommand(line);
      SerialReply((const char *)gRspBuf, gRspSeq, (const u8 *)gExtBuf, gExtLen);
      SerialLineDone();
    }
  }
#endif
#if CONTROL_DEMO
  static u16 lastSec; static u8 init;
  if (!init) { lastSec = Sec_Cnt; init = 1; return; }
  if ((u16)(Sec_Cnt - lastSec) < 2) return;
  lastSec = Sec_Cnt;
  u16 t = Menu[TIM].Val;
  t = (t < _1mS || t >= _50uS) ? _1mS : (u16)(t + 1);
  Menu[TIM].Val = t; Menu[TIM].Flg |= UPDT;
#endif
}

/* --- project: debounced auto-save of the last-used settings --------------
   The factory only persists settings on a manual K4+K2 press, so normal
   changes were lost on reboot. AutoSave() (called every main-loop pass) writes
   the existing PRM file (SaveParam) ~3 s after settings stop changing, and once
   shortly after boot to capture migrated defaults. Debounced via a checksum so
   it does not thrash the flash during knob turns. Runs regardless of PC link. */
extern u8 SaveParam(void);

static u32 SettingsSum(void)
{
  u32 s = 0, i;
  /* BTY is the live battery indicator (recomputed each tick from Vsum); it is
     not a user setting, so exclude it -- otherwise a battery voltage hovering on
     a threshold flips BTY and keeps re-triggering AutoSave (needless flash wear,
     and it can starve the debounce so a real change never settles to save). */
  for (i = 0; i < ITEM_END; i++) {
    if (i == BTY) continue;
    s = s * 131 + Menu[i].Val + ((u32)Menu[i].Src << 4);
  }
  for (i = 0; i < 4; i++)        s = s * 131 + (u32)Vt[i] * 7 + Yn[i];
  s = s * 131 + Pop[SVOL].Val + Pop[SBKL].Val * 7
             + Pop[SPDT].Val * 13 + Pop[SPCL].Val * 101;
  return s;
}

void AutoSave(void)
{
  static u32 prevSum, savedSum = 0xFFFFFFFF;     /* != any state -> one save post-boot */
  static u16 chgSec;
  static u8  init;
  u32 sum = SettingsSum();
  if (!init) { prevSum = sum; chgSec = Sec_Cnt; init = 1; return; }
  if (sum != prevSum) { prevSum = sum; chgSec = Sec_Cnt; return; }   /* still changing */
  if (sum != savedSum && (u16)(Sec_Cnt - chgSec) >= 3) {            /* stable 3 s + dirty */
    if (SaveParam() == 0) savedSum = sum;                           /* OK == 0 */
  }
}
/********************************* END OF FILE ********************************/
