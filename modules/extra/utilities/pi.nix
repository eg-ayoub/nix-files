{ self, ... }:
{
  flake.nixosModules.pi =
    { pkgs, ... }:
    let
      # numtide's pi with node and git added to its PATH (packages/pi, exposed in modules/flake)
      pi = self.packages.${pkgs.stdenv.hostPlatform.system}.pi;
    in
    {
      imports = [ self.nixosModules.llm-agents-cache ];

      config = {
        environment.systemPackages = [
          pi
          # pi-godot-helpers: runs the model's shell commands in a bwrap sandbox, and starts llama-server itself
          # (no service) while it routes review skills with a small decision model (/v1/systemone: llama.cpp >= 0.6.0)
          pkgs.bubblewrap
          pkgs.llama-cpp-vulkan
        ];
      };
    };
}
