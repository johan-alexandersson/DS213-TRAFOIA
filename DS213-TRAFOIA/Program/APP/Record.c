/********************* DS213 two-fold-scope project addition *******************
  Record.c - gapless recording. Commands and block format: Record.h.

  The FPGA keeps the last 4096 samples. With a trigger that never fires it goes on
  writing round that buffer, so reading fast enough behind it loses nothing. One
  sample of all channels takes about 6 us to read: 30,000 samples/s leave the LCD at
  full speed, and about 80,000 is the limit. See docs/FINDINGS.md.
*******************************************************************************/
#include <string.h>
#include "Sys.h"
#include "Control.h"
#include "Serial.h"
#include "Record.h"

#define BLOCKS   3
#define DEPTH    4096                     /* samples in the FPGA's buffer */
#define DRAIN_MS 4                        /* longest RecordDrain(), so a fast recording cannot stop the redraw */
#define COLS     360
#define FAST     __attribute__((optimize("O2")))
#define IRQ_OFF() do { NVIC_DisableIRQ(USB_LP_CAN1_RX0_IRQn); __DSB(); __ISB(); } while (0)
#define IRQ_ON()  NVIC_EnableIRQ(USB_LP_CAN1_RX0_IRQn)

enum { FREE, FILL, READY, SENDING };

extern u8  Track[];
extern u16 Yn[], Gain[][10];

volatile u8 Recording;
static rblk B[BLOCKS];
static volatile u8 state[BLOCKS], sendB; static u8 fillB;    /* a ring: fillB is filled, sendB goes out next */
static u8  lut[2][256], screen[COLS][3], chans;              /* raw level -> Y pixel; the LCD's rolling trace */
static u16 lutY[2], lutR[2], col, over, step, stepN;
static u32 idx, fill, ticks, period, opened, emptyAt, emptyIdx;

#ifndef RECORD_SIM                        /* a PC test build brings its own sampler */
/* One sample: level << 8 | status, as FPGA_SmplRd() but tighter. Wait for the first byte
   before writing the second: with two queued, an interrupt in between loses one and the
   last wait never ends. */
static FAST u32 Rd(u32 dev)
{
  SPI_TypeDef *s = (SPI_TypeDef *)Hw.Fpga_Spi; vu8 *ss = dev ? Hw.pOut_nSS1 : Hw.pOut_nSS0; u32 v;
  *ss = 0; s->DR = SMPL_RD;
  while (!(s->SR & SPI_I2S_FLAG_RXNE)) {}
  v = s->DR & 255; s->DR = 0;
  while (!(s->SR & SPI_I2S_FLAG_RXNE)) {}
  v |= (s->DR & 255) << 8; *ss = 1;
  return v;
}
static void ClearSampler(void) { *Hw.pOut_Clr = 1; *Hw.pOut_Clr = 0; }
#else
u32 Rd(u32 dev); void ClearSampler(void);
#endif
static void Both(u8 cmd, u16 v) { FPGA_DataWr(A_C_CH, cmd, v); FPGA_DataWr(B_D_CH, cmd, v); }

/* ---- blocks to the PC ---- */
const void *RecordNext(u32 *Bytes)
{
  if (!Recording || state[sendB] != READY) return 0;
  state[sendB] = SENDING; *Bytes = 16 + B[sendB].Head[1];
  return &B[sendB];
}
void RecordSent(void) { if (state[sendB] == SENDING) { state[sendB] = FREE; sendB = (sendB + 1) % BLOCKS; } }

static void CloseBlock(void)
{
  rblk *b = &B[fillB]; u32 width = chans == 3 ? 3 : 2;
  if (!fill) return;
  SerialHead(b->Head, 'G', sizeof(rblk) - 16 - REC_DATA + fill * width, idx - fill, fill);
  b->Ticks = ticks; b->Over = over; b->Chans = chans; SettingsFill(b->Set);
  fill = 0; state[fillB] = READY; fillB = (fillB + 1) % BLOCKS;
  SerialKick();
}
static FAST int Room(void)                /* 0 = the PC is behind: leave the samples in the FPGA */
{
  if (fill >= (chans == 3 ? REC_DATA / 3 : REC_DATA / 2)) CloseBlock();
  if (!fill) { if (state[fillB] > FILL) return 0; state[fillB] = FILL; opened = CLOCK(); }
  return 1;
}

/* ---- sampler ---- */
static FAST int Take(void)                /* one sample; 0 = there is none */
{
  u32 a = 0, b = 0, ya = 255, yb = 255, bits; u8 *d;
  if (chans & 1) { a = Rd(A_C_CH); if (a & EMPTY) return 0; ya = lut[0][a >> 8 & 255]; }
  if (chans & 2) { b = Rd(B_D_CH); if (b & EMPTY) return 0; yb = lut[1][b >> 8 & 255]; }
  bits = (a & 1) | (b & 1) << 1;
  if (chans == 3) { d = &B[fillB].Data[fill * 3]; d[0] = ya; d[1] = yb; d[2] = bits; }
  else            { d = &B[fillB].Data[fill * 2]; d[0] = chans == 1 ? ya : yb; d[1] = bits ? 1 : 0; }
  fill++; idx++;
  if (--step == 0) {
    step = stepN; d = screen[col]; d[0] = ya; d[1] = yb; d[2] = bits; if (++col == COLS) col = 0;
  }
  return 1;
}
FAST void RecordDrain(void)
{
  u32 t = CLOCK();
  if (!Recording) return;
  if (!SerialIsOpen() || !Pop[SPCL].Val) { RecordStop(); return; }
  if ((s32)((t - emptyAt) / period - (idx - emptyIdx)) >= DEPTH) { over++; emptyAt = t; emptyIdx = idx; }   /* lapped */
  if (chans & 1) FPGA_DataWr(A_C_CH, SMPL_RPTR, idx & (DEPTH - 1));    /* one chip can run empty before the other: */
  if (chans & 2) FPGA_DataWr(B_D_CH, SMPL_RPTR, idx & (DEPTH - 1));    /* start from the same sample again         */
  while (Room()) {
    if (!Take()) { emptyAt = CLOCK(); emptyIdx = idx; return; }
    if (CLOCK() - t > DRAIN_MS * MS) return;
  }
}

/* ---- main loop ---- */
static void Levels(void)                  /* raw level -> Y pixel, as WaveFormExtract() does it */
{
  u32 c, i;
  for (c = 0; c < 2; c++) {
    u16 r = Menu[c ? RNB : RNA].Val; s32 k = Gain[c][r];
    if (lutY[c] == Yn[c] && lutR[c] == r) continue;
    lutY[c] = Yn[c]; lutR[c] = r;
    for (i = 0; i < 256; i++) {
      s32 v = lutY[c] + (s16)CALIBRAT(k, (s32)i - (s32)lutY[c]);
      lut[c][i] = v > Y_SIZE ? Y_SIZE : v < Y_BASE ? Y_BASE : v;
    }
  }
}
void RecordPass(void)
{
  u32 i, j, t = Menu[TIM].Val;
  if (!Recording) return;
  Levels();
  i = (u32)(BASE_PSC[t] + 1) * (BASE_ARR[t] + 1);                       /* ticks per LCD column at this time/div */
  i = (i + ticks / 2) / ticks; stepN = i < 1 ? 1 : i > 60000 ? 60000 : i; if (step > stepN) step = stepN;
  RecordDrain();
  if (Recording && fill && state[(fillB + 1) % BLOCKS] == FREE && CLOCK() - opened > 25 * MS) CloseBlock();   /* slow rates */
  if (Menu[RUN].Val == HOLD) return;
  for (i = 0, j = col; i < COLS; i++) {                                 /* newest at the right */
    const u8 *s = screen[j]; u8 *p = &Track[4 * i];
    p[0] = s[0]; p[1] = s[1];
    if (s[2] == 255) p[2] = p[3] = 255; else { p[2] = Yn[2] + (s[2] & 1) * 20; p[3] = Yn[3] + (s[2] >> 1) * 20; }
    if (++j == COLS) j = 0;
  }
}
void RecordStop(void)
{
  u32 i;
  if (!Recording) return;
  IRQ_OFF(); Recording = 0; for (i = 0; i < BLOCKS; i++) if (state[i] != SENDING) state[i] = FREE; IRQ_ON();
  TrackClr(); SmplStart();                                              /* back to normal captures */
}
static int Num(const char **p)            /* -1 = missing */
{
  int v = 0, ok = 0;
  while (**p == ' ') (*p)++;
  while (**p >= '0' && **p <= '9') { v = v * 10 + (**p - '0'); (*p)++; ok = 1; }
  return ok ? v : -1;
}
int RecordCommand(const char *Args)
{
  int psc = Num(&Args), arr = Num(&Args), ch = Num(&Args);
  if (psc < 0) { RecordStop(); return 1; }
  if (psc > 65535 || arr < 0 || arr > 2047 || ch < 1 || ch > 3 || !SerialIsOpen()) return 0;
  SerialStreamSet(0, 0);
  IRQ_OFF(); Recording = 0; fillB = sendB = 0; memset((void *)state, FREE, sizeof state); IRQ_ON();   /* a reply is due, so no block is going out */
  ticks = (u32)(psc + 1) * (arr + 1); period = ticks * 18 / 25; if (!period) period = 1;             /* 10 ns -> 72 MHz */
  chans = ch; idx = emptyIdx = fill = over = col = 0; step = stepN = 1;
  memset(screen, 255, sizeof screen); lutR[0] = lutR[1] = 999; Levels();
  Both(SMPL_MODE, SEPARATE); Both(SMPL_PSMP, 0); Both(SMPL_PSCL, psc); Both(SMPL_TDIV, arr); Both(SMPL_RPTR, 0);
  FPGA_ByteWr(A_C_CH, TRIG_KIND, TRIG_NONE); FPGA_ByteWr(B_D_CH, TRIG_KIND, TRIG_NONE);
  ClearSampler(); emptyAt = CLOCK();
  Recording = 1;
  return 1;
}
/********************************* END OF FILE ********************************/
