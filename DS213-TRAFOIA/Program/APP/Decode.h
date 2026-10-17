/********************* DS213 two-fold-scope project addition *******************
  Decode.h - on-device logic capture + protocol decoders (UART/SPI/I2C).

  Not OEM source. Reads the FPGA's raw sample buffer (up to 4096 samples, deeper
  than the 360-px drawn Track[]) for all four channels, reduces each sample to a
  4-bit logic word, and decodes serial protocols on-device -- rendered on the
  LCD, driven from the front panel. See docs/DESIGN.md.
*******************************************************************************/
#ifndef __DECODE_H
#define __DECODE_H

  #include "Sys.h"

  #define DEC_MAX   4096        /* FPGA sample-buffer depth (SMPL_RPTR/PSMP 0..4095) */

  /* logic-bit positions inside each gLogic[] byte (one byte per captured sample) */
  #define DL_A      0x01        /* CH A analog, thresholded at its VMAX/VMIN midpoint */
  #define DL_B      0x02        /* CH B analog, thresholded                            */
  #define DL_C      0x04        /* CH C native digital (1-bit)                         */
  #define DL_D      0x08        /* CH D native digital (1-bit)                         */

  extern u8  gLogic[];          /* DEC_MAX bytes: per sample bit0=A bit1=B bit2=C bit3=D */
  extern u16 gLogicN;           /* number of valid samples captured (<= DEC_MAX)         */

  u16  CaptureRaw(u8 trigCh);   /* fresh acquisition -> gLogic[]; trigCh 0..3=FALL-trig that
                                   channel (UART), 0xFF=free-run (SPI/I2C). returns sample count */
  void DecodeMode(void);        /* modal on-screen decoder UI (front-panel long-press)     */
  u16  DecodeLog(char *out, u16 max);  /* format last decode as text for host export (DLOG) */

  /* host debug surface (Control.c DBIT/DDEC) -- drive + inspect the decoder over USB */
  extern u8 gDbgLo[2], gDbgHi[2];                 /* CH A/B captured peak min/max (last cap) */
  u16  CaptureAnalog(u8 ch, u8 *out, u16 max);    /* raw pre-threshold analog bytes (0=A 1=B) */
  u16  DecodeOnce(u8 proto, u8 baudIx, u8 srcBit);/* off-panel decode (proto 0=UART 1=SPI 2=I2C) */
  u16  DecodeRaw(u8 *out, u16 max);               /* copy last decode's raw bytes out          */
  u32  DecodeBaud(void);                          /* baud the last UART decode used            */
  u16  TermBuffer(u8 *out, u16 max);              /* copy the shell terminal ring out (TBUF)   */

#endif
/********************************* END OF FILE ********************************/
