{
  description = "RLM kernel for Blood";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/c4761e97a7a1219b83355ea42658cecc5f6d9b40";

  outputs =
    { nixpkgs, ... }:
    let
      system = "x86_64-linux";
      pkgs = nixpkgs.legacyPackages.${system};
      version = "0.0.30";
      blood = pkgs.stdenvNoCC.mkDerivation {
        pname = "blood";
        inherit version;
        src = pkgs.fetchurl {
          url = "https://github.com/anomalyco/blood/releases/download/v${version}/blood-${version}-linux-x86_64.tar.gz";
          hash = "sha256-Y0cJpd89zqC2kirW1IxCbP6SmH8UV8ShPmeKtJFc8as=";
        };
        sourceRoot = ".";
        nativeBuildInputs = [ pkgs.autoPatchelfHook ];
        dontStrip = true;
        dontAutoPatchelf = true;
        installPhase = ''
          mkdir -p "$out/bin" "$out/libexec/blood"
          cp -r blood std-store share LICENSE THIRD-PARTY-NOTICES.md UNICODE-LICENSE.txt "$out/libexec/blood/"
          ln -s "$out/libexec/blood/blood" "$out/bin/blood"
        '';
        postFixup = ''
          autoPatchelf "$out/libexec/blood/blood"
        '';
      };
    in
    {
      devShells.${system}.default = pkgs.mkShell {
        packages = [
          blood
          pkgs.clang
          pkgs.bashInteractive
          pkgs.coreutils
          pkgs.git
          pkgs.gnumake
          pkgs.nixVersions.latest
          pkgs.just
          pkgs.python3
          pkgs.diffutils
          pkgs.nixfmt
          pkgs.biome
        ];
        BLOOD_CC = "${pkgs.clang}/bin/clang";
        BLOOD_STD_STORE = "${blood}/libexec/blood/std-store";
        BLOOD_TOOLCHAIN_AUTO = "0";
      };

      formatter.${system} = pkgs.nixfmt-tree;
    };
}
