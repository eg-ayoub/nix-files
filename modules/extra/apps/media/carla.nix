{ ... }:
{
  flake.nixosModules.carla =
    { pkgs, ... }:
    let
      # NAM LV2 plugin + GUI combined (GUI not in nixpkgs, see packages/neural-amp-modeler-ui)
      nam-lv2-with-ui = pkgs.callPackage ../../../../packages/neural-amp-modeler-ui { };
    in
    {
      config = {
        environment.systemPackages = with pkgs; [
          carla # Plugin host (can bridge Windows VSTs)
          wineWow64Packages.stable # For Windows VST support
          winetricks # For installing VST dependencies
          nam-lv2-with-ui # NAM LV2 plugin + GUI
        ];
      };
    };
}
