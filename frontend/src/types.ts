export type RiskState = {
  date_utc: string;
  signals_today: number;
  trades_today: number;
  realized_r_today: number;
  daily_loss_pct: number;
  consecutive_losses: number;
  kill_switch: boolean;
  blocked: boolean;
  block_reasons: string[];
};

export type Status = {
  online: boolean;
  paused: boolean;
  signals_enabled: boolean;
  last_success: string | null;
  last_update_age_sec: number | null;
  last_error: string | null;
  last_scan_duration_sec: number | null;
  scan_count: number;
  time_offset_ms: number;
  universe: string[];
  telegram_configured: boolean;
  telegram_last_error: string | null;
  uptime_sec: number;
  risk?: RiskState;
  live_trading?: boolean;
};

export type Setup = {
  direction: "LONG" | "SHORT";
  stage: string;
  score: number;
  grade: string;
  components: Record<string, number>;
  checks: Record<string, boolean>;
  zone_low: number | null;
  zone_high: number | null;
  zone_type: string | null;
  entry: number | null;
  entry_mode: string | null;
  stop_loss: number | null;
  tps: number[];
  rrs: number[];
  countertrend: boolean;
  sweep_extreme: number | null;
  choch_level: number | null;
};

export type ScannerRow = {
  inst_id: string;
  status: string;
  stage?: string;
  price?: number;
  volume_usd_24h?: number;
  change_24h_pct?: number;
  spread_pct?: number;
  funding_rate_pct?: number;
  open_interest_usd?: number;
  trend?: string;
  major_trend?: string;
  direction?: "LONG" | "SHORT" | null;
  score?: number;
  grade?: string;
  notes?: string[];
  filter_reasons?: string[];
  reject_reason?: string | null;
  setup?: Setup | null;
  signal_issue?: string;
  updated_at: string;
  last_candle_close?: string;
};

export type Signal = {
  id: string;
  inst_id: string;
  direction: "LONG" | "SHORT";
  setup_tf: string;
  trend_tf: string;
  grade: string;
  score: number;
  components: Record<string, number>;
  entry_low: number;
  entry_high: number;
  entry_price: number;
  stop_loss: number;
  current_sl: number;
  tp1: number;
  tp2: number;
  tp3: number;
  rr1: number;
  rr2: number;
  rr3: number;
  invalidation_text: string;
  risk_pct: number;
  status: string;
  outcome: string | null;
  result_r: number | null;
  fill_price: number | null;
  tp1_hit: boolean;
  tp2_hit: boolean;
  tp3_hit: boolean;
  last_price: number | null;
  created_at: string;
  expires_at: string;
  filled_at: string | null;
  closed_at: string | null;
  distance_from_entry_pct?: number;
  open_r?: number | null;
  details: Record<string, unknown>;
  events?: { type: string; price: number | null; at: string; message: string }[];
};

export type Summary = {
  trades: number;
  wins: number;
  losses: number;
  breakeven: number;
  win_rate: number | null;
  profit_factor: number | string | null;
  total_r: number;
  avg_r: number | null;
  expectancy_r: number | null;
  avg_win_r: number | null;
  avg_loss_r: number | null;
  max_drawdown_r: number;
  net_pnl?: number;
  net_return_pct?: number;
  max_drawdown_pct?: number;
  end_balance?: number;
  start_balance?: number;
};

export type Period = { period: string; r: number; pnl: number; trades: number };

export type Report = {
  summary: Summary;
  by_direction: Record<string, Summary>;
  by_instrument: Record<string, Summary>;
  by_timeframe: Record<string, Summary>;
  daily: Period[];
  weekly: Period[];
  monthly: Period[];
  sample_size_ok: boolean;
  sample_note: string | null;
  min_trades?: number;
};
