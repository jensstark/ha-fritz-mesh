# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[semantic versioning](https://semver.org/).

## 0.1.1 - 2026-12-09

### Fixed
- The host field no longer suggests `fritz.box`: on networks where that name
  resolves to a public address the connection hung for 60 s and the dialog
  ended with "Unknown error occurred". Requests now time out after 15 s, so an
  unreachable host shows "Cannot connect".

## 0.1.0 - 2026-12-09

### Added
- First release: reads the mesh list of a FRITZ!Box (TR-064 `Hosts1`
  `X_AVM-DE_GetMeshListPath`) with fritzconnection, unpinned so the version of
  the built-in FRITZ!Box Tools integration is used.
- Config flow (host, TR-064 port, user, password as `probatio.Secret`) with
  client selection and reauthentication; options: polling interval (default
  5 minutes) and clients.
- Per access point: WLAN clients per band; for repeaters the backhaul (LAN/WLAN)
  with signal and data rate per WLAN radio, or the LAN data rate.
- Per chosen client, on a collective device: access point, band, signal, data
  rate.
- The first refresh runs in the background after Home Assistant has started, so
  the integration does not delay the start.
- Diagnostics without names, MAC or IP addresses.
