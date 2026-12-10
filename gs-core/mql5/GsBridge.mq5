//+------------------------------------------------------------------+
//| GsBridge.mq5 - MT5 <-> gs_core bridge (TCP, line protocol)       |
//| v0.2: market data OUT; ORDER / MODIFY / CLOSE commands IN;       |
//| account, positions and closes reported back.                     |
//|                                                                  |
//| Needs: HEDGING account (3 desks hold separate positions),        |
//| Algo Trading ON, and 127.0.0.1 allowed under                     |
//| Tools > Options > Expert Advisors.                               |
//| NOT compiled by the author: compile in MetaEditor (F7) and       |
//| paste any error text back.                                       |
//+------------------------------------------------------------------+
#property copyright "GoldenSwing"
#property version   "0.20"

#include <Trade\Trade.mqh>

input string InpHost         = "127.0.0.1";
input int    InpPort         = 9009;
input int    InpHistIntraday = 10000;  // bars for M1..H1
input int    InpHistHigh     = 3000;   // bars for H2, H4
input int    InpHistD1       = 2000;   // bars for D1
input long   InpMagic        = 970001; // identifies this EA's positions
input int    InpDeviation    = 30;     // max slippage, points
input double InpMaxMinLotRisk = 2.5;   // reject if the MINIMUM lot risks > this x the intended risk

ENUM_TIMEFRAMES g_tfs[9] = {PERIOD_M1, PERIOD_M3, PERIOD_M5, PERIOD_M15, PERIOD_M30,
                            PERIOD_H1, PERIOD_H2, PERIOD_H4, PERIOD_D1};
string           g_names[9] = {"M1", "M3", "M5", "M15", "M30", "H1", "H2", "H4", "D1"};
datetime         g_last_open[9];
int              g_sock = INVALID_HANDLE;
datetime         g_last_try = 0;
datetime         g_last_clk = 0;
datetime         g_last_pos = 0;
string           g_rx = "";
string           g_why = "";
bool             g_hedging = false;
CTrade           g_trade;

//--- helpers ------------------------------------------------------
void CloseSock()
{
   if(g_sock != INVALID_HANDLE)
   {
      SocketClose(g_sock);
      g_sock = INVALID_HANDLE;
   }
   g_rx = "";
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
   long off = (long)(TimeTradeServer() - TimeGMT());
   off = (long)(MathRound((double)off / 900.0) * 900.0);
   SendLine(StringFormat("HELLO|%s|%d|%I64d", _Symbol, _Digits, off));
   SendHistory();
   Print("GsBridge: synced with gs_core, server offset ", off, "s");
   return(g_sock != INVALID_HANDLE);
}

//--- trading ------------------------------------------------------
// lots so that a stop-out loses ~risk_pct of equity; "" in g_why on success
double CalcLots(const double risk_pct, const double entry, const double sl)
{
   g_why = "";
   double eq = AccountInfoDouble(ACCOUNT_EQUITY);
   double risk_money = eq * risk_pct / 100.0;
   double tick_val = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE_LOSS);
   if(tick_val <= 0.0)
      tick_val = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_VALUE);
   double tick_size = SymbolInfoDouble(_Symbol, SYMBOL_TRADE_TICK_SIZE);
   double dist = MathAbs(entry - sl);
   if(tick_val <= 0.0 || tick_size <= 0.0 || dist <= 0.0 || risk_money <= 0.0)
   {
      g_why = "cannot size: bad tick value or stop";
      return -1.0;
   }
   double loss_per_lot = dist / tick_size * tick_val;
   double step = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_STEP);
   double vmin = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MIN);
   double vmax = SymbolInfoDouble(_Symbol, SYMBOL_VOLUME_MAX);
   double lots = MathFloor(risk_money / loss_per_lot / step) * step;
   if(lots < vmin)
   {
      if(vmin * loss_per_lot > risk_money * InpMaxMinLotRisk)
      {
         g_why = StringFormat("min lot %.2f would risk %.2f vs intended %.2f", vmin, vmin * loss_per_lot, risk_money);
         return -1.0;
      }
      lots = vmin;
   }
   if(lots > vmax)
      lots = vmax;
   return NormalizeDouble(lots, 2);
}

ulong FindTicket(const string id)
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong tk = PositionGetTicket(i);
      if(tk == 0)
         continue;
      if(PositionGetInteger(POSITION_MAGIC) != InpMagic)
         continue;
      if(PositionGetString(POSITION_SYMBOL) != _Symbol)
         continue;
      if(PositionGetString(POSITION_COMMENT) == "gs:" + id)
         return tk;
   }
   return 0;
}

void DoOrder(const string id, const string side, const double risk_pct, const double sl, const double tp)
{
   if(!g_hedging)
   {
      SendLine("REJECT|" + id + "|netting account: desks would merge into one position");
      return;
   }
   MqlTick t;
   if(!SymbolInfoTick(_Symbol, t))
   {
      SendLine("REJECT|" + id + "|no tick");
      return;
   }
   bool buy = (side == "BUY");
   double entry = buy ? t.ask : t.bid;
   if((buy && sl >= entry) || (!buy && sl <= entry))
   {
      SendLine("REJECT|" + id + "|stop on the wrong side of price");
      return;
   }
   double lots = CalcLots(risk_pct, entry, sl);
   if(lots <= 0.0)
   {
      SendLine("REJECT|" + id + "|" + g_why);
      return;
   }
   double slN = NormalizeDouble(sl, _Digits);
   double tpN = NormalizeDouble(tp, _Digits);
   bool ok = buy ? g_trade.Buy(lots, _Symbol, 0.0, slN, tpN, "gs:" + id)
                 : g_trade.Sell(lots, _Symbol, 0.0, slN, tpN, "gs:" + id);
   if(!ok)
   {
      SendLine("REJECT|" + id + "|" + IntegerToString((int)g_trade.ResultRetcode()) + " " + g_trade.ResultRetcodeDescription());
      return;
   }
   long ticket = 0;
   ulong deal = g_trade.ResultDeal();
   if(deal > 0 && HistoryDealSelect(deal))
      ticket = HistoryDealGetInteger(deal, DEAL_POSITION_ID);
   SendLine(StringFormat("FILL|%s|%I64d|%s|%s|%s|%s", id, ticket, P(g_trade.ResultPrice()),
                         DoubleToString(lots, 2), P(slN), P(tpN)));
}

void HandleCommand(const string line)
{
   string p[];
   int n = StringSplit(line, '|', p);
   if(n < 2)
      return;
   if(p[0] == "ORDER" && n >= 6)
      DoOrder(p[1], p[2], StringToDouble(p[3]), StringToDouble(p[4]), StringToDouble(p[5]));
   else if(p[0] == "CLOSE")
   {
      ulong tk = FindTicket(p[1]);
      if(tk > 0)
         g_trade.PositionClose(tk);
   }
   else if(p[0] == "MODIFY" && n >= 4)
   {
      ulong tk = FindTicket(p[1]);
      if(tk > 0)
         g_trade.PositionModify(tk, NormalizeDouble(StringToDouble(p[2]), _Digits),
                                NormalizeDouble(StringToDouble(p[3]), _Digits));
   }
}

void PollCommands()
{
   if(g_sock == INVALID_HANDLE)
      return;
   uint avail = SocketIsReadable(g_sock);
   while(avail > 0)
   {
      uchar buf[];
      ArrayResize(buf, (int)avail);
      int got = SocketRead(g_sock, buf, avail, 10);
      if(got <= 0)
         break;
      g_rx += CharArrayToString(buf, 0, got, CP_UTF8);
      avail = SocketIsReadable(g_sock);
   }
   int pos;
   while((pos = StringFind(g_rx, "\n")) >= 0)
   {
      string line = StringSubstr(g_rx, 0, pos);
      g_rx = StringSubstr(g_rx, pos + 1);
      StringTrimLeft(line);
      StringTrimRight(line);
      if(StringLen(line) > 0)
         HandleCommand(line);
   }
}

void SendAccount()
{
   SendLine(StringFormat("ACCT|%s|%s|%s|%d|%s",
                         DoubleToString(AccountInfoDouble(ACCOUNT_EQUITY), 2),
                         DoubleToString(AccountInfoDouble(ACCOUNT_BALANCE), 2),
                         DoubleToString(AccountInfoDouble(ACCOUNT_MARGIN_FREE), 2),
                         (int)SymbolInfoInteger(_Symbol, SYMBOL_SPREAD),
                         DoubleToString(_Point, 8)));
}

void SendPositions()
{
   for(int i = PositionsTotal() - 1; i >= 0; i--)
   {
      ulong tk = PositionGetTicket(i);
      if(tk == 0)
         continue;
      if(PositionGetInteger(POSITION_MAGIC) != InpMagic || PositionGetString(POSITION_SYMBOL) != _Symbol)
         continue;
      string c = PositionGetString(POSITION_COMMENT);
      if(StringSubstr(c, 0, 3) != "gs:")
         continue;
      int dir = (PositionGetInteger(POSITION_TYPE) == POSITION_TYPE_BUY) ? 1 : -1;
      SendLine(StringFormat("POS|%I64u|%s|%d|%s|%s|%s|%s|%s", tk, StringSubstr(c, 3), dir,
                            DoubleToString(PositionGetDouble(POSITION_VOLUME), 2),
                            P(PositionGetDouble(POSITION_PRICE_OPEN)),
                            P(PositionGetDouble(POSITION_SL)), P(PositionGetDouble(POSITION_TP)),
                            DoubleToString(PositionGetDouble(POSITION_PROFIT) + PositionGetDouble(POSITION_SWAP), 2)));
   }
   SendLine("POSEND");
}

//--- events -------------------------------------------------------
int OnInit()
{
   for(int i = 0; i < 9; i++)
      g_last_open[i] = 0;
   g_hedging = ((ENUM_ACCOUNT_MARGIN_MODE)AccountInfoInteger(ACCOUNT_MARGIN_MODE) == ACCOUNT_MARGIN_MODE_RETAIL_HEDGING);
   if(!g_hedging)
      Print("GsBridge: WARNING - this is not a hedging account; orders will be rejected.");
   g_trade.SetExpertMagicNumber(InpMagic);
   g_trade.SetDeviationInPoints(InpDeviation);
   g_trade.SetTypeFillingBySymbol(_Symbol);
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

void OnTradeTransaction(const MqlTradeTransaction &trans, const MqlTradeRequest &request,
                        const MqlTradeResult &result)
{
   if(trans.type != TRADE_TRANSACTION_DEAL_ADD || g_sock == INVALID_HANDLE)
      return;
   HistorySelect(TimeCurrent() - 7 * 86400, TimeCurrent() + 3600);
   ulong deal = trans.deal;
   if(!HistoryDealSelect(deal))
      return;
   if(HistoryDealGetInteger(deal, DEAL_MAGIC) != InpMagic)
      return;
   if(HistoryDealGetInteger(deal, DEAL_ENTRY) != DEAL_ENTRY_OUT)
      return;
   long posid = HistoryDealGetInteger(deal, DEAL_POSITION_ID);
   double profit = HistoryDealGetDouble(deal, DEAL_PROFIT) + HistoryDealGetDouble(deal, DEAL_SWAP)
                   + HistoryDealGetDouble(deal, DEAL_COMMISSION);
   double price = HistoryDealGetDouble(deal, DEAL_PRICE);
   long why = HistoryDealGetInteger(deal, DEAL_REASON);
   string reason = "closed";
   if(why == DEAL_REASON_SL)
      reason = "sl";
   else if(why == DEAL_REASON_TP)
      reason = "tp";
   else if(why == DEAL_REASON_SO)
      reason = "stopout";
   string id = "?";
   if(HistorySelectByPosition(posid))
   {
      int n = HistoryDealsTotal();
      for(int i = 0; i < n; i++)
      {
         ulong d = HistoryDealGetTicket(i);
         if(HistoryDealGetInteger(d, DEAL_ENTRY) == DEAL_ENTRY_IN)
         {
            string c = HistoryDealGetString(d, DEAL_COMMENT);
            if(StringSubstr(c, 0, 3) == "gs:")
               id = StringSubstr(c, 3);
            break;
         }
      }
   }
   SendLine(StringFormat("CLOSED|%I64d|%s|%s|%s|%s", posid, id, DoubleToString(profit, 2), P(price), reason));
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
   PollCommands();
   if(g_sock == INVALID_HANDLE)
      return;
   // 1 Hz: heartbeat with the calculated server time + account snapshot
   if(now != g_last_clk)
   {
      g_last_clk = now;
      if(!SendLine(StringFormat("CLK|%I64d", (long)TimeTradeServer())))
         return;
      SendAccount();
   }
   // every 2 s: full snapshot of this EA's positions
   if(now - g_last_pos >= 2)
   {
      g_last_pos = now;
      SendPositions();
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
