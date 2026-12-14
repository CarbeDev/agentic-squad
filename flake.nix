{
  description = "CarbeTech Factory — reproducible autonomous software production organization";

  inputs = {
    nixpkgs.url = "github:NixOS/nixpkgs/nixpkgs-unstable";
  };

  outputs = { self, nixpkgs }:
    let
      supportedSystems = [
        "x86_64-linux"
        "aarch64-linux"
        "x86_64-darwin"
        "aarch64-darwin"
      ];
      forAllSystems = f: nixpkgs.lib.genAttrs supportedSystems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      packages = forAllSystems (pkgs:
        let
          pythonEnv = pkgs.python312.withPackages (ps: [
            ps.pyyaml
          ]);
        in
        {
          default = pkgs.writeShellApplication {
            name = "carbetech-factory";
            runtimeInputs = [
              pythonEnv
              pkgs.git
              pkgs.gh
              pkgs.jq
              pkgs.yq-go
              pkgs.bash
            ];
            text = ''
              export PYTHONPATH="${self}:''${PYTHONPATH:-}"
              exec ${pythonEnv}/bin/python3 -m factory "$@"
            '';
          };
        });

      devShells = forAllSystems (pkgs:
        let
          pythonEnv = pkgs.python312.withPackages (ps: [
            ps.pyyaml
            ps.pytest
          ]);
        in
        {
          default = pkgs.mkShell {
            name = "carbetech-factory-dev";
            packages = [
              pythonEnv
              pkgs.git
              pkgs.gh
              pkgs.jq
              pkgs.yq-go
              pkgs.bash
              pkgs.shellcheck
            ];
            shellHook = ''
              export PYTHONPATH="$PWD:''${PYTHONPATH:-}"
            '';
          };
        });

      checks = forAllSystems (pkgs:
        let
          pythonEnv = pkgs.python312.withPackages (ps: [
            ps.pyyaml
            ps.pytest
          ]);
        in
        {
          upstream-kit = pkgs.runCommand "carbetech-factory-upstream-kit" {
            nativeBuildInputs = [ pythonEnv pkgs.yq-go pkgs.git pkgs.bash ];
          } ''
            cp -R ${self} ./repo
            chmod -R u+w ./repo
            cd ./repo
            bash tests/test.sh
            touch "$out"
          '';
        });
    };
}
