// Built by tests/test_va.py against an export of the engine (VA_SOURCE) and run on its plugin (VA_PLUGIN):
//   va_knob_check PLUGIN STATE_FILE KNOB_PARAM_ID
// Loads the converter's state through the CLAP ABI, checks that what the plugin saves is byte-identical, and that moving
// the knob parameter changes the sound (the knob drives a box on the filter EG's depth).
#include "host.h"
#include <fstream>
#include <sstream>
std::vector<TestCase>& testCases() { static std::vector<TestCase> v; return v; }
int g_failures = 0;
const char* g_pluginPath = nullptr;
bool allocGuardAvailable() { return false; }
const char* allocGuardName() { return "none"; }
void allocGuardEnable(bool) {}
long allocGuardCount() { return 0; }

static std::vector<float> render(const std::string& state, int knob, double value) {
    Inst a(true);
    if (!a.load(state)) { std::printf("load failed\n"); exit(1); }
    std::vector<Bytes> ev = {on(0, 1, 0, 60, 0.8)};
    if (knob >= 0) ev.insert(ev.begin(), param(0, clap_id(knob), value));
    a.block(128, ev);
    a.run(24000);
    return a.L;
}
int main(int argc, char** argv) {
    if (argc < 4) return 2;
    g_pluginPath = argv[1];
    std::ifstream f(argv[2], std::ios::binary); std::stringstream ss; ss << f.rdbuf();
    const std::string state = ss.str();
    const int knob = std::atoi(argv[3]);
    { Inst a(false); if (!a.load(state) || a.save() != state) { std::printf("state does not read back byte-identical\n--- wrote\n%s\n--- read back\n%s\n", state.c_str(), a.save().c_str()); return 1; } }
    const auto lo = render(state, knob, 0.0), hi = render(state, knob, 1.0), rest = render(state, -1, 0);
    double diff = 0, level = 0;
    for (size_t i = 0; i < lo.size(); ++i) { diff += std::fabs(lo[i] - hi[i]); level += std::fabs(lo[i]); }
    std::printf("peaks lo %.4f hi %.4f rest %.4f\n", peak(lo), peak(hi), peak(rest));
    std::printf("mean |lo-hi| %.5f, mean |lo| %.5f, silent %d\n", diff / lo.size(), level / lo.size(), peak(rest) < 1e-6f);
    return (level > 0 && diff > 0.05 * level && peak(rest) > 1e-3f && peak(hi) < 4.f && peak(lo) < 4.f) ? 0 : 1;
}
