{ ... }:
{
  # key: imported directly and via services (invidious, calibre-docker), so
  # without it the module system applies it once per import site
  flake.nixosModules.containers =
    { pkgs, ... }:
    {
      key = "containers";
      config = {
        virtualisation = {
          containers.enable = true;
          podman = {
            enable = true;
            dockerCompat = true;
            autoPrune.enable = true;
          };
        };

        # Useful other development tools
        environment.systemPackages = with pkgs; [
          dive # look into docker image layers
          podman-tui # status of containers in the terminal
        ];
      };
    };
}
