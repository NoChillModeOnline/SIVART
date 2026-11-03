//! Host load for the HUD. Read-only: CPU %, memory and network throughput, emitted every 2 s.

use serde::Serialize;
use std::time::Duration;
use sysinfo::{Networks, System};
use tauri::{AppHandle, Emitter};

const PERIOD: Duration = Duration::from_secs(2);

#[derive(Clone, Debug, Serialize, PartialEq)]
pub struct SystemStatsEvent {
    pub cpu_pct: f32,
    pub mem_pct: f32,
    pub mem_used_gb: f32,
    /// Combined receive + transmit since the last sample, in megabits per second.
    pub net_mbps: f32,
}

pub fn pct(used: u64, total: u64) -> f32 {
    if total == 0 {
        0.0
    } else {
        (used as f64 / total as f64 * 100.0) as f32
    }
}

pub fn mbps(bytes: u64, period: Duration) -> f32 {
    let secs = period.as_secs_f64();
    if secs <= 0.0 {
        0.0
    } else {
        (bytes as f64 * 8.0 / 1_000_000.0 / secs) as f32
    }
}

pub fn spawn(app: AppHandle) {
    tauri::async_runtime::spawn(async move {
        // If the OS refuses to report, the HUD simply never receives stats.
        let (Ok(mut sys), Ok(mut nets)) = (System::new(), Networks::new_with_refreshed_list()) else {
            return;
        };
        loop {
            tokio::time::sleep(PERIOD).await;
            sys.refresh_cpu_usage();
            sys.refresh_memory();
            nets.refresh(true);
            let bytes: u64 = nets.iter().map(|(_, n)| n.received() + n.transmitted()).sum();
            let _ = app.emit(
                "system://stats",
                SystemStatsEvent {
                    cpu_pct: sys.global_cpu_usage(),
                    mem_pct: pct(sys.used_memory(), sys.total_memory()),
                    mem_used_gb: (sys.used_memory() as f64 / 1_073_741_824.0) as f32,
                    net_mbps: mbps(bytes, PERIOD),
                },
            );
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn percent_handles_zero_total() {
        assert_eq!(pct(5, 0), 0.0);
        assert_eq!(pct(1, 4), 25.0);
    }

    #[test]
    fn mbps_converts_bytes_per_period() {
        assert_eq!(mbps(2_500_000, Duration::from_secs(2)), 10.0);
        assert_eq!(mbps(1, Duration::ZERO), 0.0);
    }
}
