{ ... }:
{
  # pre-built packages of numtide's llm-agents.nix; trusted only where one of
  # them is installed. Config-only, so agent modules (pi, vibe, ...) can each
  # import it; nix.settings lists concatenate per import, which is harmless.
  flake.nixosModules.llm-agents-cache = {
    config = {
      nix.settings.extra-substituters = [ "https://cache.numtide.com" ];
      nix.settings.extra-trusted-public-keys = [
        "niks3.numtide.com-1:DTx8wZduET09hRmMtKdQDxNNthLQETkc/yaX7M4qK0g="
      ];
    };
  };
}
