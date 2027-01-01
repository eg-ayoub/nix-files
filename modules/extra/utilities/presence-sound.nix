{ ... }:
{
  flake.nixosModules.presence-sound =
    { pkgs, ... }:
    let
      presence-sound = pkgs.callPackage ../../../packages/presence-sound { };
    in
    {
      config = {
        # Allow the user timer and PipeWire to run before login and after logout.
        # This affects all enabled user units; playback itself is gated by the
        # persistent away flag in ~/.local/state/presence-sound/state.json (off
        # by default). Use `presence-sound on`, `off`, `status`, and `test`.
        # Personal WAVs in ~/.local/share/presence-sound/clips replace the
        # bundled synthetic test clips whenever that directory contains WAVs.
        users.users.ayoub.linger = true;

        environment.systemPackages = [ presence-sound ];

        systemd.user.services.presence-sound = {
          description = "Play sparse presence sounds when manually enabled";
          serviceConfig = {
            Type = "oneshot";
            ExecStart = "${presence-sound}/bin/presence-sound run";
            TimeoutStartSec = 30;
            NoNewPrivileges = true;
            PrivateTmp = true;
            StandardOutput = "journal";
            StandardError = "journal";
          };
        };

        systemd.user.timers.presence-sound = {
          description = "Check whether a presence sound should play";
          wantedBy = [ "timers.target" ];
          timerConfig = {
            OnActiveSec = "5min";
            OnUnitActiveSec = "10min";
            AccuracySec = "1min";
          };
        };
      };
    };
}
