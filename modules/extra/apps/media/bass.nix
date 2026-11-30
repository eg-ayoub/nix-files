{ self, ... }:
{
  flake.nixosModules.bass =
    { pkgs, ... }:
    let
      # NAM LV2 plugin + GUI combined (GUI not in nixpkgs, see packages/neural-amp-modeler-ui)
      nam-lv2-with-ui = self.packages.${pkgs.stdenv.hostPlatform.system}.neural-amp-modeler-ui;
      carla-wrapped = self.packages.${pkgs.stdenv.hostPlatform.system}.carla-wrapped;
    in
    {
      config = {
        environment.systemPackages = with pkgs; [
          carla-wrapped # Plugin host (can bridge Windows VSTs)
          wineWow64Packages.stable # For Windows VST support
          winetricks # For installing VST dependencies

          ## -- Plugins
          nam-lv2-with-ui # NAM LV2 plugin + GUI
          yabridge
          yabridgectl
          guitarix-vst
          guitarix
          lsp-plugins
          calf
          dragonfly-reverb
          kapitonov-plugins-pack
          ratatouille-lv2
          tone3000

          ## --- Practice
          tuxguitar
          hydrogen
        ];
      };
    };
}
