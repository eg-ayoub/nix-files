{ ... }:
{
  flake.nixosModules.scarlett =
    { pkgs, ... }:
    {
      config = {
        environment.systemPackages = with pkgs; [
          alsa-scarlett-gui
        ];
      };
    };
}
