//! GoldenSwing core. Step 1: the nine-timeframe candle engine.
//!
//! Data flow:  MT5 (MQL5 bridge EA) --TCP lines--> proto --> Engine --> events
//! All bar times are SERVER-time epoch seconds, exactly as MT5 reports them,
//! so bucket boundaries (H4, D1 ...) match MT5's own bars.

pub mod analyst;
pub mod bar;
pub mod brain;
pub mod conviction;
pub mod desks;
pub mod engine;
pub mod forecast;
pub mod http;
pub mod indicators;
pub mod learn;
pub mod net;
pub mod proto;
pub mod relations;
pub mod risk;
pub mod tf;
pub mod tickbars;
pub mod timeutil;
pub mod trader;

#[cfg(test)]
pub mod testutil;
