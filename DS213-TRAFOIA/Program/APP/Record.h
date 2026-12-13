/********************* DS213 two-fold-scope project addition *******************
  Record.h - gapless recording, streamed over the USB serial port.

  REC <psc> <arr> <chans>   start: one sample every (psc+1)*(arr+1) * 10 ns, arr 0..2047
                            chans 1 = A and C, 2 = B and D, 3 = all
  REC                       stop
  Each block goes out as a 'G' message (Serial.h): number = index of its first sample,
  extra = samples in it, body = the fields of rblk after the header.

  NOTE: include AFTER "Sys.h".
*******************************************************************************/
#ifndef __RECORD_H
#define __RECORD_H

  #define REC_DATA 1920                      // sample bytes per block
  typedef struct {
    u32 Head[4];                             // message header
    u32 Ticks;                               // sample period in 10 ns
    u16 Over;                                // times 4096 samples were lost so far
    u8  Chans, Rsvd;
    u8  Set[96];                             // settings, as in a frame from byte 1440 on
    u8  Data[REC_DATA];                      // per sample: chans 3: A, B, C | D << 1
  } rblk;                                    //             else:    analog, digital

  extern volatile u8 Recording;              // the sampler belongs to Record.c

  int  RecordCommand(const char *Args);      // 1 = started or stopped, 0 = bad arguments
  void RecordStop(void);
  void RecordPass(void);                     // once per redraw: updates Track[]
  void RecordDrain(void);                    // read what the sampler has; call it often
  const void *RecordNext(u32 *Bytes);        // Serial.c: next full block, or 0
  void RecordSent(void);                     // Serial.c: that block is out (or given up)

#endif
/********************************* END OF FILE ********************************/
