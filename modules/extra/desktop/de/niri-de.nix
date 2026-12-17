{ self, ... }:
{
  flake.nixosModules.niri-de =
    { pkgs, ... }:
    {
      imports = [
        self.nixosModules.niri
        self.nixosModules.noctalia-shell
        self.nixosModules.nautilus
        self.nixosModules.fonts
      ];

      config = {
        services.gnome.gnome-keyring.enable = true;
        xdg.terminal-exec = {
          enable = true;
          settings.default = [
            "dev.zellij.Zellij.desktop"
            "kitty.desktop"
          ];
        };
        environment.systemPackages = [
          pkgs.adw-gtk3
          pkgs.adwaita-icon-theme
          pkgs.capitaine-cursors
        ];
      };
    };
}
