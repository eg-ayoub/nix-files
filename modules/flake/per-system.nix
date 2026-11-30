{ ... }:
{
  systems = [ "x86_64-linux" ];

  perSystem =
    { pkgs, inputs', ... }:
    {
      # `nix fmt`
      formatter = pkgs.nixfmt-tree;

      packages = {
        # `nix build .#pi`, to try the wrapper without rebuilding a host
        pi = import ../../packages/pi {
          inherit pkgs;
          inherit (pkgs) lib;
          pi-agent = inputs'.llm-agents.packages.pi;
        };

        # `nix run .#update-images`, also run weekly by the update-inputs workflow
        update-images = import ../../packages/update-images { inherit pkgs; };

        # `nix build .#neural-amp-modeler-ui`, GUI for the NAM LV2 plugin
        neural-amp-modeler-ui = pkgs.callPackage ../../packages/neural-amp-modeler-ui { };

        # `nix build .#carla-wrapped`, carla wrapped with extra libraries for plugins.
        carla-wrapped = pkgs.callPackage ../../packages/carla { };
      };
    };
}
