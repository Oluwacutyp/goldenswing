//+------------------------------------------------------------------+
//| GsBridge.mq5 - thin bridge: MT5 -> gs_core (TCP, line protocol)  |
//| Step 1: market data only. NO trading code in this version.       |
//|                                                                  |
//| Setup: Tools > Options > Expert Advisors > allow the address     |
//| 127.0.0.1 (sockets need it listed), attach to the XAUUSD chart.  |
//| NOT compiled by the author: compile in MetaEditor (F7) and       |
//| report any error text.                                           |
//+------------------------------------------------------------------+
#property copyright "GoldenSwing"
#property version   "0.10"

input string InpHost         = "127.0.0.1";
input int    InpPort         = 9009;
input int    InpHistIntraday = 10000;  // bars for M1..H1
input int    InpHistHigh     = 3000;   // bars for H2, H4
input int    InpHistD1       = 2000;   // bars for D1

ENUM_TIMEFRAMES g_tfs[9] = {PERIOD_M1, PERIOD_M3, PERIOD_M5, PERIOD_M15, PERIOD_M30,
                            PERIOD_H1, PERIOD_H2, PERIOD_H4, PERIOD_D1};
string           g_names[9] = {"M1", "M3", "M5", "M15", "M30", "H1", "H2", "H4", "D1"};
datetime         g_last_open[9];
int              g_sock = INVALID_HANDLE;
datetime         g_last_try = 0;
datetime         g_last_clk = 0;

//--- helpers ------------------------------------------------------
void CloseSock()
{
   if(g_sock != INVALID_HANDLE)
   {
      SocketClose(g_sock);
      g_sock = INVALID_HANDLE;
   }
}

string P(const double v)
{
   return DoubleToString(v, _Digits);
}

bool SendLine(const string s)
{
   if(g_sock == INVALID_HANDLE)
      return false;
   string line = s + "\n";
   uchar buf[];
   int n = StringToCharArray(line, buf, 0, WHOLE_ARRAY, CP_UTF8) - 1; // drop trailing 0
   if(n <= 0)
      return false;
   int sent = SocketSend(g_sock, buf, (uint)n);
   if(sent != n)
   {
      Print("GsBridge: send failed, closing socket. err ", GetLastError());
      CloseSock();
      return false;
   }
   return true;
}

string BarFields(const MqlRates &r)
{
   return StringFormat("%I64d|%s|%s|%s|%s|%I64d|%d",
                       (long)r.time, P(r.open), P(r.high), P(r.low), P(r.close),
                       r.tick_volume, r.spread);
}

int HistCount(const ENUM_TIMEFRAMES tf)
{
   if(tf == PERIOD_D1)
      return InpHistD1;
   if(tf == PERIOD_H2 || tf == PERIOD_H4)
      return InpHistHigh;
   return InpHistIntraday;
}

//--- history: closed bars only (shift 1 = skip the forming bar) -----
void SendHistory()
{
   for(int i = 0; i < 9; i++)
   {
      ENUM_TIMEFRAMES tf = g_tfs[i];
      g_last_open[i] = iTime(_Symbol, tf, 0);   // set BEFORE copying: nothing is lost
      int want = HistCount(tf);
      MqlRates r[];
      ArraySetAsSeries(r, false);               // oldest first
      int got = -1;
      for(int a = 0; a < 40; a++)               // cold terminal: history syncs lazily
      {
         got = CopyRates(_Symbol, tf, 1, want, r);
         if(got >= MathMin(want, 50))
            break;
         Sleep(500);
      }
      if(got <= 0)
      {
         Print("GsBridge: no history for ", g_names[i], " err ", GetLastError());
         continue;
      }
      for(int k = 0; k < got; k++)
         if(!SendLine("HIST|" + g_names[i] + "|" + BarFields(r[k])))
            return;
      Print("GsBridge: sent ", got, " ", g_names[i], " bars");
   }
   SendLine("HISTEND");
}

bool ConnectAndSync()
{
   g_sock = SocketCreate();
   if(g_sock == INVALID_HANDLE)
   {
      Print("GsBridge: SocketCreate failed ", GetLastError());
      return false;
   }
   if(!SocketConnect(g_sock, InpHost, (uint)InpPort, 1000))
   {
      Print("GsBridge: cannot reach gs_core at ", InpHost, ":", InpPort,
            " err ", GetLastError(), " (is gs_core running? is the address allowed?)");
      CloseSock();
      return false;
   }
   // server - UTC, robust to a stale last tick; rounded to 15 minutes
   long off = (long)(TimeTradeServer() - TimeGMT());
   off = (long)(MathRound((double)off / 900.0) * 900.0);
   SendLine(StringFormat("HELLO|%s|%d|%I64d", _Symbol, _Digits, off));
   SendHistory();
   Print("GsBridge: synced with gs_core, server offset ", off, "s");
   return(g_sock != INVALID_HANDLE);
}

//--- events -------------------------------------------------------
int OnInit()
{
   for(int i = 0; i < 9; i++)
      g_last_open[i] = 0;
   EventSetMillisecondTimer(250);
   return(INIT_SUCCEEDED);
}

void OnDeinit(const int reason)
{
   EventKillTimer();
   CloseSock();
}

void OnTick()
{
   if(g_sock == INVALID_HANDLE)
      return;
   MqlTick t;
   if(!SymbolInfoTick(_Symbol, t))
      return;
   SendLine(StringFormat("TICK|%I64d|%s|%s|%I64u", t.time_msc, P(t.bid), P(t.ask), t.volume));
}

void OnTimer()
{
   datetime now = TimeLocal();
   if(g_sock == INVALID_HANDLE)
   {
      if(now - g_last_try < 3)
         return;
      g_last_try = now;
      ConnectAndSync();
      return;
   }
   // 1 Hz heartbeat with the (calculated) server time - works with the market closed
   if(now != g_last_clk)
   {
      g_last_clk = now;
      if(!SendLine(StringFormat("CLK|%I64d", (long)TimeTradeServer())))
         return;
   }
   // a new bar opened on a timeframe => the previous one just closed
   for(int i = 0; i < 9; i++)
   {
      datetime t0 = iTime(_Symbol, g_tfs[i], 0);
      if(t0 == 0)
         continue;
      if(g_last_open[i] == 0)
      {
         g_last_open[i] = t0;
         continue;
      }
      if(t0 != g_last_open[i])
      {
         MqlRates r[];
         ArraySetAsSeries(r, true);
         if(CopyRates(_Symbol, g_tfs[i], 1, 1, r) == 1)
         {
            string tag = (i == 0) ? "M1|" : ("OFF|" + g_names[i] + "|");
            if(!SendLine(tag + BarFields(r[0])))
               return;
            g_last_open[i] = t0;
         }
      }
   }
}
