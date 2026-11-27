//+------------------------------------------------------------------+
//| M36_LevelDump.mq5                                                 |
//| Read-only parity helper for Phase 1 acceptance test I3.           |
//|                                                                  |
//| Rebuilds the M36.1 liquidity map with the EA's own code (copied   |
//| unchanged from M36.1 lines 429-594, drawing removed) and writes   |
//| it to Common Files\XLS_M36_<symbol>_levels.csv.                   |
//|                                                                  |
//| It places no orders and changes nothing: it only reads prices.    |
//| Run it on the XAUUSDm chart as a Script (not an EA), then compare |
//| with:  python tools/compare_levels.py <csv> <check.json>          |
//+------------------------------------------------------------------+
#property script_show_inputs
#property version "1.00"

input string InpSymbol                = "";   // Blank = chart symbol
input int    InpBarsToLoad            = 500;
input int    InpSwingLeftBars         = 3;
input int    InpSwingRightBars        = 3;
input int    InpSwingLookback         = 150;
input int    InpAsianStartHour        = 0;
input int    InpAsianEndHour          = 6;
input bool   InpUsePreviousDayLevels  = true;
input bool   InpUseAsianSessionLevels = true;
input bool   InpUseH1SwingLevels      = true;
input bool   InpUseM15SwingLevels     = true;

#define MAX_LEVELS 32

enum ENUM_LEVEL_SOURCE
{
   LEVEL_PREVIOUS_DAY = 0,
   LEVEL_ASIAN_SESSION = 1,
   LEVEL_H1_SWING = 2,
   LEVEL_M15_SWING = 3
};

struct LiquidityLevel
{
   string name;
   double price;
   datetime formed;
   ENUM_LEVEL_SOURCE source;
   bool isHigh;
   bool valid;
};

LiquidityLevel g_levels[MAX_LEVELS];
int g_levelCount = 0;
string g_symbol = "";

double NormalizePrice(const double price)
{
   return NormalizeDouble(price, (int)SymbolInfoInteger(g_symbol, SYMBOL_DIGITS));
}

void AddLevel(const string name,const double price,const datetime formed,
              const ENUM_LEVEL_SOURCE source,const bool isHigh)
{
   if(price<=0 || g_levelCount>=MAX_LEVELS)
      return;
   double tolerance=SymbolInfoDouble(g_symbol,SYMBOL_POINT)*2.0;
   for(int i=0;i<g_levelCount;i++)
   {
      if(g_levels[i].valid && MathAbs(g_levels[i].price-price)<=tolerance &&
         g_levels[i].isHigh==isHigh)
         return;
   }
   int n=g_levelCount++;
   g_levels[n].name=name;
   g_levels[n].price=NormalizePrice(price);
   g_levels[n].formed=formed;
   g_levels[n].source=source;
   g_levels[n].isHigh=isHigh;
   g_levels[n].valid=true;
}

bool GetRates(const ENUM_TIMEFRAMES tf,const int count,MqlRates &rates[])
{
   ArraySetAsSeries(rates,true);
   int copied=CopyRates(g_symbol,tf,0,count,rates);
   return (copied>=count);
}

void BuildPreviousDayLevels()
{
   if(!InpUsePreviousDayLevels)
      return;
   MqlRates d1[];
   if(!GetRates(PERIOD_D1,3,d1))
      return;
   AddLevel("PDH",d1[1].high,d1[1].time,LEVEL_PREVIOUS_DAY,true);
   AddLevel("PDL",d1[1].low,d1[1].time,LEVEL_PREVIOUS_DAY,false);
}

void BuildAsianLevels()
{
   if(!InpUseAsianSessionLevels)
      return;
   if(InpAsianStartHour<0 || InpAsianStartHour>23 ||
      InpAsianEndHour<0 || InpAsianEndHour>23 ||
      InpAsianStartHour==InpAsianEndHour)
      return;

   MqlRates m15[];
   int need=MathMin(InpBarsToLoad,500);
   ArraySetAsSeries(m15,true);
   int copied=CopyRates(g_symbol,PERIOD_M15,0,need,m15);
   if(copied<10)
      return;

   MqlDateTime nowStruct;
   TimeToStruct(TimeCurrent(),nowStruct);
   int todayKey=nowStruct.year*10000+nowStruct.mon*100+nowStruct.day;

   double high=-DBL_MAX, low=DBL_MAX;
   datetime firstTime=0;
   bool found=false;

   for(int i=copied-1;i>=1;i--)
   {
      MqlDateTime bar;
      TimeToStruct(m15[i].time,bar);
      int key=bar.year*10000+bar.mon*100+bar.day;
      if(key!=todayKey)
         continue;
      bool inSession=false;
      if(InpAsianStartHour<InpAsianEndHour)
         inSession=(bar.hour>=InpAsianStartHour && bar.hour<InpAsianEndHour);
      else
         inSession=(bar.hour>=InpAsianStartHour || bar.hour<InpAsianEndHour);
      if(!inSession)
         continue;
      if(!found)
      {
         firstTime=m15[i].time;
         found=true;
      }
      if(m15[i].high>high) high=m15[i].high;
      if(m15[i].low<low) low=m15[i].low;
   }

   bool sessionComplete=(InpAsianStartHour<InpAsianEndHour)
                        ? (nowStruct.hour>=InpAsianEndHour)
                        : (nowStruct.hour>=InpAsianEndHour && nowStruct.hour<InpAsianStartHour);
   if(found && sessionComplete)
   {
      AddLevel("ASIAN HIGH",high,firstTime,LEVEL_ASIAN_SESSION,true);
      AddLevel("ASIAN LOW",low,firstTime,LEVEL_ASIAN_SESSION,false);
   }
}

void BuildSwingLevels(const ENUM_TIMEFRAMES tf,const ENUM_LEVEL_SOURCE source,
                      const string label)
{
   MqlRates r[];
   int count=MathMin(InpSwingLookback+InpSwingLeftBars+InpSwingRightBars+5,InpBarsToLoad);
   if(!GetRates(tf,count,r))
      return;

   int addedHigh=0,addedLow=0;
   for(int i=InpSwingRightBars+1;
       i<count-InpSwingLeftBars && (addedHigh<4 || addedLow<4);
       i++)
   {
      bool swingHigh=true,swingLow=true;
      for(int j=1;j<=InpSwingLeftBars;j++)
      {
         if(r[i].high<=r[i+j].high) swingHigh=false;
         if(r[i].low>=r[i+j].low) swingLow=false;
      }
      for(int j=1;j<=InpSwingRightBars;j++)
      {
         if(r[i].high<=r[i-j].high) swingHigh=false;
         if(r[i].low>=r[i-j].low) swingLow=false;
      }
      if(swingHigh && addedHigh<4)
      {
         AddLevel(label+" SWING HIGH",r[i].high,r[i].time,source,true);
         addedHigh++;
      }
      if(swingLow && addedLow<4)
      {
         AddLevel(label+" SWING LOW",r[i].low,r[i].time,source,false);
         addedLow++;
      }
   }
}

void OnStart()
{
   g_symbol=(StringLen(InpSymbol)==0 ? _Symbol : InpSymbol);
   if(!SymbolSelect(g_symbol,true))
   {
      Print("M36_LevelDump: cannot select ",g_symbol);
      return;
   }
   g_levelCount=0;
   BuildPreviousDayLevels();
   BuildAsianLevels();
   if(InpUseH1SwingLevels)
      BuildSwingLevels(PERIOD_H1,LEVEL_H1_SWING,"H1");
   if(InpUseM15SwingLevels)
      BuildSwingLevels(PERIOD_M15,LEVEL_M15_SWING,"M15");

   string fileName="XLS_M36_"+g_symbol+"_levels.csv";
   int handle=FileOpen(fileName,FILE_WRITE|FILE_CSV|FILE_COMMON|FILE_ANSI,';');
   if(handle==INVALID_HANDLE)
   {
      Print("M36_LevelDump: cannot open ",fileName,"; error ",GetLastError());
      return;
   }
   int digits=(int)SymbolInfoInteger(g_symbol,SYMBOL_DIGITS);
   FileWrite(handle,"time_current","index","name","price","formed","source","side");
   for(int i=0;i<g_levelCount;i++)
      FileWrite(handle,(long)TimeCurrent(),i,g_levels[i].name,
                DoubleToString(g_levels[i].price,digits),(long)g_levels[i].formed,
                (int)g_levels[i].source,(g_levels[i].isHigh ? "HIGH" : "LOW"));
   FileClose(handle);
   Print("M36_LevelDump: wrote ",g_levelCount," levels to Common Files\\",fileName);
}
//+------------------------------------------------------------------+
