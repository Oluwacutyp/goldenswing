//! The nine timeframes the system analyses simultaneously.

#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, PartialOrd, Ord)]
pub enum Tf {
    M1,
    M3,
    M5,
    M15,
    M30,
    H1,
    H2,
    H4,
    D1,
}

impl Tf {
    pub const ALL: [Tf; 9] = [
        Tf::M1,
        Tf::M3,
        Tf::M5,
        Tf::M15,
        Tf::M30,
        Tf::H1,
        Tf::H2,
        Tf::H4,
        Tf::D1,
    ];

    pub fn secs(self) -> i64 {
        match self {
            Tf::M1 => 60,
            Tf::M3 => 180,
            Tf::M5 => 300,
            Tf::M15 => 900,
            Tf::M30 => 1800,
            Tf::H1 => 3600,
            Tf::H2 => 7200,
            Tf::H4 => 14400,
            Tf::D1 => 86400,
        }
    }

    pub fn name(self) -> &'static str {
        match self {
            Tf::M1 => "M1",
            Tf::M3 => "M3",
            Tf::M5 => "M5",
            Tf::M15 => "M15",
            Tf::M30 => "M30",
            Tf::H1 => "H1",
            Tf::H2 => "H2",
            Tf::H4 => "H4",
            Tf::D1 => "D1",
        }
    }

    pub fn from_name(s: &str) -> Option<Tf> {
        match s.trim().to_ascii_uppercase().as_str() {
            "M1" => Some(Tf::M1),
            "M3" => Some(Tf::M3),
            "M5" => Some(Tf::M5),
            "M15" => Some(Tf::M15),
            "M30" => Some(Tf::M30),
            "H1" => Some(Tf::H1),
            "H2" => Some(Tf::H2),
            "H4" => Some(Tf::H4),
            "D1" => Some(Tf::D1),
            _ => None,
        }
    }

    /// Position in `Tf::ALL` (M1 = 0 ... D1 = 8).
    pub fn index(self) -> usize {
        self as usize
    }

    /// Start of the bucket containing server-time `t` (aligned to server midnight).
    pub fn bucket_start(self, t: i64) -> i64 {
        t - t.rem_euclid(self.secs())
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn buckets_align_to_server_midnight() {
        let midnight: i64 = 86_400 * 20_000;
        for tf in Tf::ALL {
            let s = tf.secs();
            for off in [0, 1, s - 1, s, s + 1, 2 * s + 7] {
                let expect = midnight + (off / s) * s;
                assert_eq!(tf.bucket_start(midnight + off), expect, "{:?} off {}", tf, off);
            }
        }
        assert_eq!(Tf::D1.bucket_start(midnight + 86_399), midnight);
        assert_eq!(Tf::H4.bucket_start(midnight + 5 * 3600), midnight + 4 * 3600);
    }

    #[test]
    fn names_round_trip_and_index_matches_all() {
        for (i, tf) in Tf::ALL.iter().enumerate() {
            assert_eq!(tf.index(), i);
            assert_eq!(Tf::from_name(tf.name()), Some(*tf));
        }
        assert_eq!(Tf::from_name("h1"), Some(Tf::H1));
        assert_eq!(Tf::from_name("W1"), None);
    }
}
