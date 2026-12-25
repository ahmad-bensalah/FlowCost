# Live customer sites. Kept equal to [[sites]] in config.toml (tests/test_infra.py checks it).
sites = {
  "apt-01" = { kind = "airport", customer = "cust-a", sensors = 420 }
  "apt-02" = { kind = "airport", customer = "cust-a", sensors = 160 }
  "apt-03" = { kind = "airport", customer = "cust-b", sensors = 240, lifecycle = false }
  "apt-04" = { kind = "airport", customer = "cust-c", sensors = 90 }
  "apt-05" = { kind = "airport", customer = "cust-d", sensors = 300 }
  "apt-06" = { kind = "airport", customer = "cust-b", sensors = 120, lifecycle = false }
  "stn-01" = { kind = "station", customer = "cust-e", sensors = 260 }
  "stn-02" = { kind = "station", customer = "cust-e", sensors = 140 }
  "stn-03" = { kind = "station", customer = "cust-e", sensors = 70, lifecycle = false }
  "stn-04" = { kind = "station", customer = "cust-f", sensors = 180 }
  "stn-05" = { kind = "station", customer = "cust-f", sensors = 60 }
  "stn-06" = { kind = "station", customer = "cust-g", sensors = 110 }
  "apt-07" = { kind = "airport", customer = "cust-c", sensors = 150 }
}

eks_nodes = 99
