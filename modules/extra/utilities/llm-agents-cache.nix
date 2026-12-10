{ ... }:
{
  # pre-built packages of numtide's llm-agents.nix; trusted only where one of
  # them is installed. Config-only, so agent modules (pi, vibe, ...) can each
  # import it. The explicit key makes the module system dedupe repeated
  # imports (same trick as flake-parts' flakeModules), so nix.settings lists
  # are not concatenated twice on hosts with several agents.
  flake.nixosModules.llm-agents-cache = {
    key = "llm-agents-cache";
    config = {
      nix.settings.extra-substituters = [ "https://cache.numtide.com" ];
      nix.settings.extra-trusted-public-keys = [
        "niks3.numtide.com-1:DTx8wZduET09hRmMtKdQDxNNthLQETkc/yaX7M4qK0g="
      ];
    };
  };
}
