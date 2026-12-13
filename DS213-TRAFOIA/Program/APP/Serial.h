/********************* DS213 two-fold-scope project addition *******************
  Serial.h - USB serial port (CDC ACM) beside the USB disk.

  Commands: one ASCII line each, the same verbs as the disk channel (Control.c).
  Messages to the PC: a 16-byte header, then the body.
     bytes 0..2   A5 'D' 'S'
     byte  3      type: 'R' reply, 'F' frame, 'G' gapless recording (Record.h)
     bytes 4..7   u32 length of the body
     bytes 8..11  u32 number   ('R': response sequence, 'F': captures completed)
     bytes 12..15 u32 extra    ('R': 0, 'F': bit 0 measurements included, bits 8.. frame count)
  'R' body: 112 bytes of result text (NUL-padded), then the extended payload.
  'F' body: the payload of an FRM response. Sent unasked after STRM 1 (Control.c).

  NOTE: include AFTER "Sys.h".
*******************************************************************************/
#ifndef __SERIAL_H
#define __SERIAL_H

  #define CLOCK() (DWT->CYCCNT)              // free-running 72 MHz counter
  #define MS      72000u                     // clock cycles per millisecond

  // USB_prop.c, in the USB interrupt
  void SerialUsbReset(void);
  void SerialOpen(u8 On);                    // DTR: the PC opened or closed the port
  u8  *SerialLineCoding(u16 Length);

  // main loop
  void SerialInit(void);                     // before USB_Init()
  void SerialPoll(void);                     // gives up on a PC that stopped reading
  const char *SerialLine(void);              // a complete command, or 0
  void SerialLineDone(void);                 // ready for the next command
  int  SerialIsOpen(void);
  void SerialHead(u32 *h, u8 Type, u32 Len, u32 Number, u32 Extra);
  void SerialKick(void);                     // a recording block is ready
  int  SerialReplyBusy(void);                // the payload buffer is still being sent
  void SerialReply(const char *Txt, u32 Seq, const u8 *Ext, u32 Len);
  void SerialStreamSet(u8 On, u32 GapMs);    // send captures unasked, at most one per GapMs
  void SerialStream(void);                   // sends the newest capture if it is time

#endif
/********************************* END OF FILE ********************************/
