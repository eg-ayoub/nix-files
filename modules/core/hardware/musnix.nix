{ inputs, ... }:
{
  # Real-time audio optimizations for NixOS (musnix).
  # Requires the `audio` module for PipeWire.
  flake.nixosModules.musnix =
    { ... }:
    {
      imports = [
        inputs.musnix.nixosModules.musnix
      ];

      config = {
        # Enable JACK compatibility in PipeWire for pro audio (only on hosts that import this module)
        services.pipewire.jack.enable = true;

        musnix = {
          enable = true;
          # RT kernel disabled: rebuilding the kernel every week is too slow.
          # kernel = {
          #   realtime = true;
          #   packages = pkgs.linuxPackages_latest;
          # };
          rtirq.enable = true;
        };

        core.users.ayoub.extra-groups = [
          "audio"
          "realtime"
        ];
      };
    };
}
