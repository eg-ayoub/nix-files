{ ... }:
{
  flake.nixosModules.presence-sound =
    { pkgs, ... }:
    let
      presence-sound = pkgs.callPackage ../../../packages/presence-sound { };
    in
    {
      config = {
        # Allow the user timers and PipeWire to run before login and after logout.
        # This affects all enabled user units; playback itself is gated by the
        # persistent away flag in ~/.local/state/presence-sound/state.json (off
        # by default). Use `presence-sound on`, `off`, `status`, and `test`.
        # Day WAVs go in clips/day (the legacy clips root also works), night
        # WAVs in clips/night, and the 08:00 alarm WAV in clips/alarm. Bundled
        # clips are a day fallback only; night and alarm stay silent until their
        # own clips are added. Day is 08:00-00:00; night is 00:00-08:00.
        users.users.ayoub.linger = true;

        environment.systemPackages = [ presence-sound ];

        systemd.user.services = {
          presence-sound = {
            description = "Play small clusters of presence sounds when manually enabled";
            serviceConfig = {
              Type = "oneshot";
              ExecStart = "${presence-sound}/bin/presence-sound run";
              TimeoutStartSec = "10min";
              NoNewPrivileges = true;
              PrivateTmp = true;
              StandardOutput = "journal";
              StandardError = "journal";
            };
          };

          presence-sound-alarm = {
            description = "Play the morning presence alarm when manually enabled";
            serviceConfig = {
              Type = "oneshot";
              ExecStart = "${presence-sound}/bin/presence-sound alarm";
              TimeoutStartSec = "1min";
              NoNewPrivileges = true;
              PrivateTmp = true;
              StandardOutput = "journal";
              StandardError = "journal";
            };
          };
        };

        systemd.user.timers = {
          presence-sound = {
            description = "Check the hourly presence-cluster schedule";
            wantedBy = [ "timers.target" ];
            timerConfig = {
              OnCalendar = "*-*-* *:00/10:00";
              Persistent = true;
              AccuracySec = "1min";
            };
          };

          presence-sound-alarm = {
            description = "Trigger the presence alarm every morning at 08:00";
            wantedBy = [ "timers.target" ];
            timerConfig = {
              OnCalendar = "*-*-* 08:00:00";
              Persistent = false;
              AccuracySec = "1min";
            };
          };
        };
      };
    };
}
