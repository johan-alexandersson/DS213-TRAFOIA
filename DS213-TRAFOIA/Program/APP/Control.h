/********************* DS213 two-fold-scope project addition *******************
  Control.h - host/LLM control hook for the factory oscilloscope.

  Not OEM source. See docs/DESIGN.md (Path FACTORY).
  Phase 2a: prove injected control drives the live scope (no USB).        [done]
  Phase 2b: Transport A' - host writes commands to a reserved disk sector. [done]
  G3:       read-back - host reads a reserved sector for command results.

  NOTE: include AFTER "Sys.h" (uses u8/u16/u32 typedefs).
*******************************************************************************/
#ifndef __CONTROL_H
#define __CONTROL_H

  #define FW_VERSION 1                       // answer to VER; add 1 for every firmware change that is released

  void PollControl(void);                    // call once per main-loop iteration
  #define FRM_LEN 1920                       // bytes FrameFill() writes
  void FrameFill(u8 *d, int meas);            // one screen for the PC, see Control.c
  void SettingsFill(u8 *d);                   // its bytes 1440..1526
  void PollFrame(void);                       // answers FRM, feeds the stream; safe during the redraw
  void AutoSave(void);                        // debounced persist of last-used settings

  // MSD hooks (AppDisk.c). Return 1 if the sector access was a control command/
  // response (firmware must then NOT touch flash for it).
  int  ControlDiskWrite(u8 *pBuf, u32 Addr);
  int  ControlDiskRead (u8 *pBuf, u32 Addr, u16 n);

#endif
/********************************* END OF FILE ********************************/
