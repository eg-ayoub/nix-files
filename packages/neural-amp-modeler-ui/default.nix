{
  lib,
  stdenv,
  fetchFromGitHub,
  pkg-config,
  cairo,
  libx11,
  xorgproto,
  lv2,
  neural-amp-modeler-lv2,
  runCommand,
}:

let
  ui = stdenv.mkDerivation (_finalAttrs: {
    pname = "neural-amp-modeler-ui";
    version = "0-unstable-2026-06-07";

    src = fetchFromGitHub {
      owner = "brummer10";
      repo = "neural-amp-modeler-ui";
      rev = "ee23316ceb47256273414dda1a5b640f35d41d4e";
      hash = "sha256-DvonS7YqHAnDDsxBoGMbfG/lnENve2aZ9NdWaKXxrAE=";
      fetchSubmodules = true;
    };

    nativeBuildInputs = [ pkg-config ];
    buildInputs = [
      cairo
      libx11
      xorgproto
      lv2
    ];

    # The UI makefile expects the NAM LV2 bundle to exist at INSTALL_DIR
    # We point it at the nixpkgs LV2 plugin so the check passes
    preBuild = ''
      export INSTALL_DIR=${neural-amp-modeler-lv2}/lib/lv2
    '';

    installPhase = ''
      runHook preInstall

      # Build the UI bundle into a temp location
      make INSTALL_DIR=$TMPDIR/lv2
      mkdir -p $out/lib/lv2
      cp -r bin/Neural_Amp_Modeler_ui.lv2 $out/lib/lv2/

      runHook postInstall
    '';

    meta = {
      homepage = "https://github.com/brummer10/neural-amp-modeler-ui";
      description = "GUI for the Neural Amp Modeler LV2 plugin";
      license = lib.licenses.gpl3;
      platforms = lib.platforms.linux;
    };
  });
in

# Combine the LV2 plugin with its UI by copying (not symlinking) into one tree
runCommand "neural-amp-modeler-lv2-with-ui-${neural-amp-modeler-lv2.version}" { } ''
  mkdir -p $out/lib/lv2
  cp -r ${neural-amp-modeler-lv2}/lib/lv2/neural_amp_modeler.lv2 $out/lib/lv2/
  chmod -R u+w $out/lib/lv2/neural_amp_modeler.lv2
  # Copy UI files into the NAM LV2 bundle
  cp -r ${ui}/lib/lv2/Neural_Amp_Modeler_ui.lv2/* $out/lib/lv2/neural_amp_modeler.lv2/
''
