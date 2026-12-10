{ inputs, ... }:
{
  # key: imported by several services and by rollback, so without it the
  # module system applies it once per import site
  flake.nixosModules.sops =
    { ... }:
    {
      key = "sops";
      imports = [
        inputs.sops-nix.nixosModules.sops
      ];

      config = {
        sops.age.keyFile = "/var/lib/sops-nix/key.txt";
        # install secrets from a systemd unit, which restarts services with systemctl; the default
        # activation script asks switch-to-configuration instead, a mechanism NixOS is removing
        sops.useSystemdActivation = true;
      };
    };
}
