#!/bin/sh
# Makes tests/repository: a small package repository (Oscairn's RFC 0031) signed with
# throwaway keys, for tests/test_published.py. Its "builds" are text files, never loaded: the
# tests stand in for perfconv/clapinfo.py.
#   tests/make_repository.sh OSCAIRN-SIGN BUILD-INDEX.PY tests/repository
# BUILD-INDEX.PY of 2026-11-13 or later: it writes each release in pieces (RFC 0031).
# OSCAIRN-SIGN is Oscairn's oscairn-sign; BUILD-INDEX.PY is scripts/build-index.py of
# github.com/oscairn/packages. The keys are made in a temporary folder and thrown away.
set -eu
sign=$1 build_index=$2 out=$3
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
key() { "$sign" key "$work/$1.key" | awk '{print $3}'; }
root_key=$(key root) index_key=$(key index) publisher_key=$(key publisher)
printf '%s\n' "$index_key" > "$work/index-key.pub"
"$sign" file "$work/root.key" "$work/index-key.pub" "$work/index-key.sig"
index_sig=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))[0]["signature"])' "$work/index-key.sig")

repo=$work/repo
mkdir -p "$repo/publishers" "$repo/packages"
cat > "$repo/repository-config.json" <<EOF
{"repository": "org.example.test", "name": "Test", "blobBase": "https://example.invalid/blobs-", "mirrors": [],
 "rootKey": "$root_key", "indexKey": {"key": "$index_key", "signature": "$index_sig"}}
EOF
echo '{"format": "oscairn.repository-revocations", "version": 1, "keys": [], "builds": [], "versions": []}' > "$repo/revoked.json"
cat > "$repo/publishers/org.oscairn.json" <<EOF
{"format": "oscairn.repository-publisher", "version": 1, "id": "org.oscairn", "name": "Test publisher",
 "key": "$publisher_key", "verification": "https://example.invalid/.well-known/oscairn-publisher.json"}
EOF
echo "test licence" > "$work/LICENSE"

# release ID VERSION YANKED CHANNEL [ASSET-DEPENDENCY] -- PLUGIN-ARGS...: a plugin package, both platforms (PLATFORMS=... for others)
release() {
    id=$1 version=$2 yanked=$3 channel=$4 dep=$5; shift 5
    file=$1 ids=$2 name=$3; shift 3
    mkdir -p "$repo/packages/$id"
    builds=""
    for platform in ${PLATFORMS:-macos-arm64 linux-arm64}; do
        mkdir -p "$work/b/$id-$version/$platform"
        echo "$ids $version $platform" > "$work/b/$id-$version/$platform/$file"
        "$sign" build "$work/publisher.key" clap "$ids" "$version" "$platform" "$work/b/$id-$version/$platform/$file" > /dev/null
        builds="$builds $platform=$work/b/$id-$version/$platform/$file"
    done
    deparg=""; depjson=""
    if [ -n "$dep" ]; then deparg="--asset-dependency $dep 1.0.0"; depjson=", \"dependencies\": {\"assets\": [{\"id\": \"$dep\", \"version\": \"1.0.0\"}]}"; fi
    # shellcheck disable=SC2086
    "$sign" plugin-package --key "$work/publisher.key" --license MIT --license-file "$work/LICENSE" \
        --source https://example.invalid/src "v$version" $deparg "$@" \
        "$repo/packages/$id/$version.olib" clap "$id" "$version" "$name" $builds > /dev/null
    write_record "$id" "$version" "$yanked" "$channel" "$depjson" "[$(echo ${PLATFORMS:-macos-arm64 linux-arm64} | sed 's/[a-z0-9_-]*/"&"/g; s/" "/", "/g')]"
}
write_record() {
    sha=$(shasum -a 256 "$repo/packages/$1/$2.olib" | awk '{print $1}')
    size=$(wc -c < "$repo/packages/$1/$2.olib" | tr -d ' ')
    cat > "$repo/packages/$1/$2.json" <<EOF
{"format": "oscairn.repository-release", "version": 1, "id": "$1", "release": "$2", "publisher": "org.oscairn",
 "summary": "test", "license": "MIT", "channel": "$4", "platforms": $6, "yanked": $3,
 "source": {"url": "https://example.invalid/src", "revision": "v$2"}$5,
 "archive": {"path": "$2.olib", "sha256": "$sha", "size": $size}}
EOF
}

mkdir -p "$repo/packages/org.oscairn.fm-cartridges" "$work/cartridges"
echo "cartridge" > "$work/cartridges/rom1a.syx"
"$sign" asset-package --key "$work/publisher.key" --license MIT --source https://example.invalid/src v1.0.0 \
    "$repo/packages/org.oscairn.fm-cartridges/1.0.0.olib" org.oscairn.fm-cartridges 1.0.0 Cartridges "$work/cartridges" > /dev/null
sha=$(shasum -a 256 "$repo/packages/org.oscairn.fm-cartridges/1.0.0.olib" | awk '{print $1}')
size=$(wc -c < "$repo/packages/org.oscairn.fm-cartridges/1.0.0.olib" | tr -d ' ')
cat > "$repo/packages/org.oscairn.fm-cartridges/1.0.0.json" <<EOF
{"format": "oscairn.repository-release", "version": 1, "id": "org.oscairn.fm-cartridges", "release": "1.0.0",
 "publisher": "org.oscairn", "summary": "test", "license": "MIT", "yanked": null,
 "source": {"url": "https://example.invalid/src", "revision": "v1.0.0"},
 "archive": {"path": "1.0.0.olib", "sha256": "$sha", "size": $size}}
EOF

# FM: 0.6.0 and 0.6.1 in the series the converter supports, 0.6.2 yanked, 0.6.3 beta, 0.7.0 past it.
release org.oscairn.fm 0.6.0 null stable org.oscairn.fm-cartridges oscairn-fm.clap org.oscairn.fm "Oscairn FM"
release org.oscairn.fm 0.6.1 null stable org.oscairn.fm-cartridges oscairn-fm.clap org.oscairn.fm "Oscairn FM"
release org.oscairn.fm 0.6.2 '"broken"' stable org.oscairn.fm-cartridges oscairn-fm.clap org.oscairn.fm "Oscairn FM"
release org.oscairn.fm 0.6.3 null beta org.oscairn.fm-cartridges oscairn-fm.clap org.oscairn.fm "Oscairn FM"
release org.oscairn.fm 0.7.0 null stable org.oscairn.fm-cartridges oscairn-fm.clap org.oscairn.fm "Oscairn FM"
# The effects: eight plugins in one bundle, each with its own version (as org.oscairn.effects 0.6.0 holds them).
release org.oscairn.effects 0.6.0 null stable "" oscairn-effects.clap \
    org.oscairn.effects.reverb@0.10.0,org.oscairn.effects.eq@0.4.0,org.oscairn.effects.delay@0.5.0,org.oscairn.effects.dynamics@0.6.0,org.oscairn.effects.tremolo-rotary@0.5.0,org.oscairn.effects.chorus@0.5.0,org.oscairn.effects.amp-chain@0.5.0,org.oscairn.rotary@0.4.0 \
    "Oscairn Effects" \
    --plugin org.oscairn.effects.reverb@0.10.0 Reverb --plugin org.oscairn.effects.eq@0.4.0 EQ \
    --plugin org.oscairn.effects.delay@0.5.0 Delay --plugin org.oscairn.effects.dynamics@0.6.0 Dynamics \
    --plugin org.oscairn.effects.tremolo-rotary@0.5.0 "Tremolo & Rotary" \
    --plugin org.oscairn.effects.chorus@0.5.0 Chorus --plugin org.oscairn.effects.amp-chain@0.5.0 "Amp Chain" \
    --plugin org.oscairn.rotary@0.4.0 "Oscairn Rotary"

# A plugin with a build for macos-arm64 only.
PLATFORMS=macos-arm64 release org.oscairn.sfizz 0.8.1 null stable "" oscairn-sampler.clap org.oscairn.sfizz "Oscairn Sampler"

python3 "$build_index" --repo "$repo" --oscairn-sign "$sign" --cache "$work/cache" --out "$work/site" --serial 1
"$sign" file "$work/index.key" "$work/site/repository.json" "$work/site/repository.sig"
rm -rf "$out"
mkdir -p "$out"
cp -R "$work/site/repository.json" "$work/site/repository.sig" "$work/site/index" "$work/site/revocations" "$out/"
while read -r blob; do
    mkdir -p "$out/blobs/$(echo "$blob" | cut -c1-2)"
    cp "$work/cache/$blob" "$out/blobs/$(echo "$blob" | cut -c1-2)/$blob"
done < "$work/site/blobs.txt"
echo "$root_key" > "$out/ROOT_KEY"
