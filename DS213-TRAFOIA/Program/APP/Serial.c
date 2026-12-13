/********************* DS213 two-fold-scope project addition *******************
  Serial.c - USB serial port beside the USB disk. Format: Serial.h.

  macOS lets only administrators open a raw disk, but anyone can open a serial
  port, so this needs no password. Endpoint 3 carries the data, endpoint 4 (notify)
  is required by the class and never used. Messages are sent straight from the
  caller's buffer, one packet per interrupt.
*******************************************************************************/
#include <string.h>
#include "Sys.h"
#include "USB_lib.h"
#include "USB_conf.h"
#include "Serial.h"

#define TXT_LEN 112                       /* with the header this is two whole packets */
#define IRQ_OFF() do { NVIC_DisableIRQ(USB_LP_CAN1_RX0_IRQn); __DSB(); __ISB(); } while (0)
#define IRQ_ON()  NVIC_EnableIRQ(USB_LP_CAN1_RX0_IRQn)

enum { IDLE, REPLY };                     /* what is being sent */

static u32 hdr[(16 + TXT_LEN) / 4];
static const u8 *tP, *tP2; static u32 tN, tN2; static u8 tZlp;   /* message being sent: two parts */
static volatile u8 tx, isOpen, lineReady, rxHeld;
static u32 txSince;
static u16 rxBuf[32]; static u8 rxN, rxPos, lineN;
static char line[64];
static u8 coding[8] = {0x00, 0xC2, 0x01, 0x00, 0, 0, 8, 0};      /* 115200 8N1; has no effect */

/* ---- in the USB interrupt, or with it off ---- */
static void TxPump(void)                  /* next packet of the current message */
{
  u32 n, i; const u16 *s; vu16 *d;
  if (!tN && tN2) { tP = tP2; tN = tN2; tN2 = 0; }
  if (!tN && !tZlp) { tx = IDLE; return; }
  n = tN > 64 ? 64 : tN;
  tZlp = (n == 64 && tN == 64 && !tN2);   /* ends on a full packet: mark the end with an empty one */
  s = (const u16 *)tP; d = (vu16 *)(ENDP3_TXADDR * 2 + PMAAddr);
  for (i = (n + 1) / 2; i; i--) { *d = *s++; d += 2; }
  tP += n; tN -= n;
  SetEPTxCount(ENDP3, n); SetEPTxStatus(ENDP3, EP_TX_VALID);
}
static void TxAbort(void)
{
  SetEPTxStatus(ENDP3, EP_TX_NAK); tN = tN2 = 0; tZlp = 0; tx = IDLE;
}
static void RxPump(void)                  /* collect a line; hold the PC off while one is waiting */
{
  while (rxPos < rxN && !lineReady) {
    char c = ((char *)rxBuf)[rxPos++];
    if (c == '\n' || c == '\r') { if (lineN) { line[lineN] = 0; lineN = 0; lineReady = 1; } }
    else if (lineN < sizeof line - 1) line[lineN++] = c;
  }
  if (rxPos >= rxN && rxHeld) { rxHeld = 0; SetEPRxStatus(ENDP3, EP_RX_VALID); }
}
void EP3_IN_Callback(void)  { TxPump(); }
void EP3_OUT_Callback(void)
{
  rxN = (u8)GetEPRxCount(ENDP3); rxPos = 0; rxHeld = 1;
  PMAToUserBufferCopy((u8 *)rxBuf, ENDP3_RXADDR, rxN);
  RxPump();
}
void SerialUsbReset(void)
{
  isOpen = lineReady = rxHeld = 0; rxN = rxPos = lineN = 0; tN = tN2 = 0; tZlp = 0; tx = IDLE;
  SetEPType(ENDP3, EP_BULK);
  SetEPTxAddr(ENDP3, ENDP3_TXADDR); SetEPTxStatus(ENDP3, EP_TX_NAK);
  SetEPRxAddr(ENDP3, ENDP3_RXADDR); SetEPRxCount(ENDP3, 64); SetEPRxStatus(ENDP3, EP_RX_VALID);
  SetEPType(ENDP4, EP_INTERRUPT);
  SetEPTxAddr(ENDP4, ENDP4_TXADDR); SetEPTxStatus(ENDP4, EP_TX_NAK); SetEPRxStatus(ENDP4, EP_RX_DIS);
}
void SerialOpen(u8 On)
{
  if (On == isOpen) return;
  isOpen = On; lineN = 0; TxAbort();
}
u8 *SerialLineCoding(u16 Length)
{
  if (Length == 0) { pInformation->Ctrl_Info.Usb_wLength = 7; return 0; }
  return coding;
}

/* ---- main loop ---- */
void SerialInit(void)
{
  CoreDebug->DEMCR |= CoreDebug_DEMCR_TRCENA_Msk;                /* start CLOCK() */
  DWT->CTRL |= DWT_CTRL_CYCCNTENA_Msk;
}
static void Send(u8 kind, const void *a, u32 na, const void *b, u32 nb)
{
  IRQ_OFF();
  if (isOpen && tx == IDLE) {
    tP = a; tN = na; tP2 = b; tN2 = nb; tZlp = 0; tx = kind; txSince = CLOCK(); TxPump();
  }
  IRQ_ON();
}
void SerialPoll(void)
{
  if (tx == IDLE) return;
  IRQ_OFF();
  if (tx != IDLE && CLOCK() - txSince > 1000 * MS) TxAbort();
  IRQ_ON();
}
const char *SerialLine(void) { return lineReady && tx == IDLE ? line : 0; }
void SerialLineDone(void)    { if (!lineReady) return; IRQ_OFF(); lineReady = 0; RxPump(); IRQ_ON(); }
int  SerialReplyBusy(void)   { return tx == REPLY; }
void SerialReply(const char *Txt, u32 Seq, const u8 *Ext, u32 Len)
{
  memset(hdr, 0, sizeof hdr);
  hdr[0] = 0x5344A5u | (u32)'R' << 24; hdr[1] = TXT_LEN + Len; hdr[2] = Seq;
  strncpy((char *)&hdr[4], Txt, TXT_LEN - 1);
  Send(REPLY, hdr, sizeof hdr, Ext, Len);
}
/********************************* END OF FILE ********************************/
