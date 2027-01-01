{
  description = "RLM kernel for Blood";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/c4761e97a7a1219b83355ea42658cecc5f6d9b40";

  outputs =
    { nixpkgs, ... }:
    let
      forAllSystems = nixpkgs.lib.genAttrs [ "x86_64-linux" ];
    in
    {
      devShells = forAllSystems (
        system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          version = "0.0.30";
          release =
            {
              x86_64-linux = {
                arch = "x86_64";
                hash = "sha256-Y0cJpd89zqC2kirW1IxCbP6SmH8UV8ShPmeKtJFc8as=";
              };
            }
            .${system} or (throw "No Blood ${version} release configured for ${system}");
          blood = pkgs.stdenvNoCC.mkDerivation {
            pname = "blood";
            inherit version;
            src = pkgs.fetchurl {
              url = "https://github.com/anomalyco/blood/releases/download/v${version}/blood-${version}-linux-${release.arch}.tar.gz";
              inherit (release) hash;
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
          default = pkgs.mkShell {
            packages = [
              blood
              pkgs.clang
              pkgs.bashInteractive
              pkgs.coreutils
              pkgs.git
              pkgs.nixVersions.latest
              pkgs.just
              pkgs.diffutils
              pkgs.nixfmt
              pkgs.shfmt
              pkgs.biome
            ];
            BLOOD_CC = "${pkgs.clang}/bin/clang";
            BLOOD_STD_STORE = "${blood}/libexec/blood/std-store";
            BLOOD_TOOLCHAIN_AUTO = "0";
          };
        }
      );

      formatter = forAllSystems (system: nixpkgs.legacyPackages.${system}.nixfmt-tree);
    };
}
