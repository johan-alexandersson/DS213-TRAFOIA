/********************* (C) COPYRIGHT 2010 e-Design Co.,Ltd. ********************
  DS213_APP Menu.h                                               Author : bure
*******************************************************************************/
#ifndef __MENU_H
#define __MENU_H

  #ifdef STM32F30X
    #include "STM32F30x.h"
  #elif STM32F10X_HD
    #include "STM32F10x.h"
  #endif

  typedef struct {
    uc8* STR;      // ������ʾ���ַ���ָ��
    uc16 X0;       // ������ʾ��ˮƽ��ʼλ��
    uc16 Y0;       // ������ʾ�Ĵ�ֱ��ʼλ��
    uc16 Min;      // �����������С����ֵ
    uc16 Max;      // ����������������ֵ
    u16  Val;      // �������ֵ
    u8   Src;      // �����������Դ���
    u8   Flg;      // ���Ʊ�־
  } uimenu;

  typedef enum {
//  CHAR = 0x00,   // ��������������ʾ
//  INVR = 0x01,   // �������ݷ�����ʾ
//  HIDE = 0x04,   // ����ʾ��������
    FLSH = 0x04,   // Flashing
    UPDT = 0x08,   // ˢ����ʾ��������
    LOOP = 0x10,   // Value ֵ�ڵ��ڵ�ͷʱѭ��, ����ֹͣ
    SLCT = 0x80,   // ���� Value ѡ����ʾ�ַ���
    FNUM = 0x40,
    PCNT = 0x20,
    TCNT = 0x01,
  } menu_item_flg; // For Menu[Item].flg
  
  typedef enum {
    CPA, RNA, CPB, RNB, T3S, T4S, XNP, V_T, TRG, SYN,
    TIM, OUT, FRQ, YNP, V_1, V_2, T_0, T_1, T_2,
    CAL, TM2, TM1, VM2, VM1, RUN, BTY, ITEM_END,
  }umenu_itemu; // For Menu[Item]

  typedef enum {
    AUTO, NORM, SNGL, SLOW,
  } synchronous_mode; //  For Menu[SYN]

  typedef enum {
    MAX, MIN, VPP, RMS, AVG, D_V , VTH, B_V,
  }measure_v;   // For Measure V

  typedef enum {
    PTWH, PTWL, CYCL, FQRN, DUTY, D_T
  }measure_f_t; // For Measure F & T

  typedef enum {
    _1S,  _500mS, _200mS, _100mS,  _50mS,  _20mS, _10mS,  _5mS, 
    _2mS,   _1mS, _500uS, _200uS, _100uS,  _50uS, _20uS, _10uS, 
    _5uS,   _2uS,   _1uS, _500nS, _200nS, _100nS,
  }time_base; // For SetBase

  #define HOLD       0
  #define SMPL       1
  #define SINE       0
  #define TRIAN      1
  #define SAW        2
  #define DGTL       3
  // project: extra generator wave types (OUT_TYP[] 4..7). Selectable on the OUT
  // knob; no Menu[]/Pop[] array resize (would break the bios PRM layout).
  //   PUL25/PUL75 = square w/ 25%/75% duty (DGTL timer path, CCR = ARR*duty/100)
  //   NOISE       = analog DAC/DMA path, WfBuf refilled with PRNG each GenTick
  //   SWEEP       = square, GenTick walks the DGTL freq table; FRQ knob = rate
  #define PUL25      4
  #define PUL75      5
  #define NOISE      6
  #define SWEEP      7
  // outputs that drive the digital (square/timer) path -> may use the full FRQ
  // table (up to 8 MHz); the analog path (Sine/Tri/Saw/Noise) is clamped <=50KHz.
  #define GEN_DGTL(v) ((v) == DGTL || (v) == PUL25 || (v) == PUL75 || (v) == SWEEP)

  extern uimenu Menu[], Pop[];
  extern uc8    DGTL_PSC[], ANLG_PSC[], XNP_MAX[], V_RANGE[][8];
  extern uc16   DGTL_ARR[], ANLG_ARR[], BASE_PSC[], BASE_ARR[], BASE_KP1[];
  extern u16    Diff[][10], Gain[][10], Slope[2], Yn[], Vt[], Item, Kind, Line;
  extern uc8    V_RANGE_X10[][8];              // project: x10 V/div labels (DC10/AC10)
  extern u8     PopUpdt;
  extern u16    MeasT[4][6];

  void UpdtMainMenu(void);
  void GenApply(void);                         // project: route OUT/FRQ -> gen hardware
  void GenTick(void);                          // project: noise refill + sweep stepping
  void GenNoiseFill(u32 n);                    // project: PRNG-fill the gen DMA buffer
  void GenInit(void);                          // project: post-LoadParam gen state assert
  extern u8 GenDuty;                           // project: square duty %, 1..99
  u16  IndxInc(u16 Val, u16 Unit, u16 Indx);
  u16  IndxDec(u16 Val, u16 Unit, u16 Indx);
  void PopValInc(u16 Line, u16 Unit);
  void PopValDec(u16 Line, u16 Unit);

#endif

/********************************* END OF FILE ********************************/
