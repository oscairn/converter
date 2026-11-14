// Built by tests/test_pcm.py against an export of the engine (PCM_SOURCE) and run on its plugin (PCM_PLUGIN):
//   pcm_state_check PLUGIN ASSET_DIR STATE_FILE SNAPSHOT_FILE KEY TEXT_STATE_FILE STORE_INDEX
// Loads the converter's CLAP state and its sound-contexts snapshot through the CLAP ABI (waveforms resolved as the file
// <id>.owf in ASSET_DIR, samples from the store packs STORE_INDEX lists, one line each: id pack offset length preload,
// as `samplepack list` gives them), checks that what the plugin saves is byte-identical to each, that KEY sounds, and
// that the same state carrying the sound's text form instead of its blob saves as STATE_FILE (the engine's own
// text-to-blob writer gives the converter's blob).
#include "host.h"
#include <fstream>
#include <sstream>
std::vector<TestCase>& testCases() { static std::vector<TestCase> v; return v; }
int g_failures = 0;
const char* g_pluginPath = nullptr;
std::string g_assetDir;
std::map<std::string, StoreEntry> g_store;
std::map<std::string, TestTone> g_tones;
bool allocGuardAvailable() { return false; }
const char* allocGuardName() { return "none"; }
void allocGuardEnable(bool) {}
long allocGuardCount() { return 0; }

static std::string slurp(const char* path) { std::ifstream f(path, std::ios::binary); std::stringstream ss; ss << f.rdbuf(); return ss.str(); }

int main(int argc, char** argv) {
    if (argc < 8) return 2;
    g_pluginPath = argv[1];
    g_assetDir = argv[2];
    {
        std::istringstream index(slurp(argv[7]));
        std::string id; StoreEntry e;
        while (index >> id >> e.pack >> e.offset >> e.length >> e.preload) g_store[id] = e;
    }
    const std::string state = slurp(argv[3]), snapshot = slurp(argv[4]);
    Inst a;
    if (!a.load(state)) { std::printf("state did not load\n"); return 1; }
    if (a.save() != state) { std::printf("state does not read back byte-identical\n--- wrote\n%s--- read back\n%s", state.c_str(), a.save().c_str()); return 1; }
    {
        Inst t;
        if (!t.load(slurp(argv[6])) || t.save() != state) { std::printf("the text form does not save as the converter's blob\n%s", t.save().c_str()); return 1; }
    }
    a.block(128, {on(0, 1, 0, int16_t(std::atoi(argv[5])), 0.8)});
    a.run(9600);
    std::printf("peak %.4f\n", peak(a.L));
    Inst c;
    Stream in; in.data = snapshot;
    if (!c.contexts->state->load(c.p, &in.in)) { std::printf("snapshot did not load\n"); return 1; }
    Stream out;
    if (!c.contexts->state->save(c.p, &out.out) || out.data != snapshot) {
        std::printf("snapshot does not read back byte-identical\n--- wrote\n%s--- read back\n%s", snapshot.c_str(), out.data.c_str());
        return 1;
    }
    return peak(a.L) > 1e-3f && peak(a.L) < 4.f ? 0 : 1;  // (the host's own default sound, sine.wav, is not in ASSET_DIR)
}
