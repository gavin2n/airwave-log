namespace AirwaveLog.Server;

internal static class DemoSeed
{
    public static void SeedIfEmpty(ArchiveStore store)
    {
        if (store.GetSyncStatus(null, false, false).Counts.Transmissions > 0) return;

        store.SyncBatch(new SyncBatchRequest
        {
            Device = new DevicePayload { Id = "demo-tablet-uk-ma", Name = "Galaxy Tab Active (Demo)", Model = "SM-T636B", AppVersion = "1.0.0" },
            Trip = new TripPayload
            {
                Id = "trip-uk-channel-home",
                Name = "UK English Channel Base",
                Mode = "HOME",
                Region = "UK",
                StartedUtc = "2026-12-26T06:00:00Z",
                Notes = "Demo monitoring session — Dover Coastguard + Airband"
            },
            Transmissions =
            [
                new TransmissionPayload
                {
                    ClientUuid = "demo-uk-mar16-1", TripId = "trip-uk-channel-home",
                    StartedUtc = "2026-12-26T06:15:00Z", EndedUtc = "2026-12-26T06:15:06Z", DurationMs = 6000,
                    FreqHz = 156800000, Modulation = "NFM", BandwidthHz = 16000,
                    ChannelLabel = "Marine Ch 16 Distress/Hailing", Band = "MARINE", Mode = "HOME",
                    RssiDb = -46.2, SnrDb = 24.5, Lat = 51.1279, Lon = 1.3134, AltM = 18,
                    Transcript = "Pan-Pan relay, Dover Coastguard monitoring small craft warning southwest force 6.",
                    Starred = true
                },
                new TransmissionPayload
                {
                    ClientUuid = "demo-uk-air1215-1", TripId = "trip-uk-channel-home",
                    StartedUtc = "2026-12-26T06:18:00Z", EndedUtc = "2026-12-26T06:18:05Z", DurationMs = 5000,
                    FreqHz = 124600000, Modulation = "AM", BandwidthHz = 25000,
                    ChannelLabel = "London Information (S)", Band = "AIRBAND", Mode = "HOME",
                    RssiDb = -52.8, SnrDb = 19.1, Lat = 51.1400, Lon = 1.2800, AltM = 20,
                    Transcript = "G-ABCD Basic Service London Information QNH 1018 hectopascals crossing Dover."
                }
            ],
            TelemetryPoints =
            [
                new TelemetryPayload
                {
                    ClientUuid = "demo-adsb-klm1023", TripId = "trip-uk-channel-home",
                    Source = "ADSB", TargetId = "4840D6", CallsignOrName = "KLM1023",
                    ObservedUtc = "2026-12-26T06:16:30Z", Lat = 51.18, Lon = 1.42, AltM = 11582
                },
                new TelemetryPayload
                {
                    ClientUuid = "demo-ais-dover", TripId = "trip-uk-channel-home",
                    Source = "AIS", TargetId = "235009123", CallsignOrName = "PRIDE OF DOVER",
                    ObservedUtc = "2026-12-26T06:16:00Z", Lat = 51.08, Lon = 1.48, AltM = 0
                }
            ],
            RfiMasks =
            [
                new RfiMaskPayload { VehicleName = "Demo Overland 4x4", CalibratedUtc = "2026-12-26T06:05:00Z" }
            ]
        });

        store.SyncBatch(new SyncBatchRequest
        {
            Device = new DevicePayload { Id = "demo-tablet-uk-ma", Name = "Galaxy Tab Active (Demo)", Model = "SM-T636B", AppVersion = "1.0.0" },
            Trip = new TripPayload
            {
                Id = "trip-morocco-atlas-2026",
                Name = "Atlas & Merzouga Overland",
                Mode = "DESERT",
                Region = "MA",
                StartedUtc = "2026-12-26T07:00:00Z",
                Notes = "Demo desert crossing session — PMR446 + CB27"
            },
            Transmissions =
            [
                new TransmissionPayload
                {
                    ClientUuid = "demo-ma-pmr8-1", TripId = "trip-morocco-atlas-2026",
                    StartedUtc = "2026-12-26T08:15:00Z", EndedUtc = "2026-12-26T08:15:04Z", DurationMs = 4000,
                    FreqHz = 446093750, Modulation = "NFM", BandwidthHz = 12500,
                    ChannelLabel = "PMR446 Ch 8 (Calling)", Band = "PMR446", Mode = "DESERT",
                    RssiDb = -49.0, SnrDb = 22.0, Lat = 31.3450, Lon = -7.4200, AltM = 1780,
                    Transcript = "Convoy check on Tizi n'Tichka pass, soft sand near ridge, standing by recovery."
                }
            ],
            TrackPoints =
            [
                new TrackPointPayload { TripId = "trip-morocco-atlas-2026", ObservedUtc = "2026-12-26T07:00:00Z", Lat = 31.6295, Lon = -7.9811, AltM = 466 },
                new TrackPointPayload { TripId = "trip-morocco-atlas-2026", ObservedUtc = "2026-12-26T08:15:00Z", Lat = 31.3450, Lon = -7.4200, AltM = 1780 },
                new TrackPointPayload { TripId = "trip-morocco-atlas-2026", ObservedUtc = "2026-12-26T15:00:00Z", Lat = 31.1024, Lon = -4.0118, AltM = 720 }
            ]
        });
    }
}
