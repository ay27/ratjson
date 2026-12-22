// Head-to-head benchmark harness for simdjson (On-Demand + DOM) matching
// ratjson's preloaded-buffer, median-ms, decimal MB/s (bytes / 1e6 / s) method.
//
// Build (outside the git repo):
//   g++ -O3 -march=native -std=c++17 -I<simdjson_dir> \
//     bench/simdjson_bench.cpp <simdjson_dir>/simdjson.cpp \
//     -o /workspace/bench_json/simdjson_bench
//
// Usage:
//   simdjson_bench <file> --pointer <rfc6901> --warmup <N> --iters <N>

#include "simdjson.h"

#include <algorithm>
#include <chrono>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

namespace {

constexpr int kMaxWalkDepth = 1024;

template <typename T>
inline void do_not_optimize(const T& value) {
  asm volatile("" : : "r,m"(value) : "memory");
}

std::string json_escape(std::string_view s) {
  std::string out;
  out.reserve(s.size() + 4);
  for (unsigned char c : s) {
    switch (c) {
      case '"':
        out += "\\\"";
        break;
      case '\\':
        out += "\\\\";
        break;
      case '\b':
        out += "\\b";
        break;
      case '\f':
        out += "\\f";
        break;
      case '\n':
        out += "\\n";
        break;
      case '\r':
        out += "\\r";
        break;
      case '\t':
        out += "\\t";
        break;
      default:
        if (c < 0x20) {
          char buf[8];
          std::snprintf(buf, sizeof(buf), "\\u%04x", c);
          out += buf;
        } else {
          out.push_back(static_cast<char>(c));
        }
        break;
    }
  }
  return out;
}

inline uint64_t mix_u64(uint64_t acc, uint64_t val) {
  return (acc * 1099511628211ULL) ^ val;
}

inline uint64_t mix_sv(uint64_t acc, std::string_view sv) {
  acc = mix_u64(acc, static_cast<uint64_t>(sv.size()));
  if (!sv.empty()) {
    acc = mix_u64(acc, static_cast<unsigned char>(sv.front()));
    acc = mix_u64(acc, static_cast<unsigned char>(sv.back()));
  }
  return acc;
}

inline uint64_t mix_number(uint64_t acc, simdjson::ondemand::number num) {
  switch (num.get_number_type()) {
    case simdjson::ondemand::number_type::unsigned_integer:
      return mix_u64(acc, num.get_uint64());
    case simdjson::ondemand::number_type::signed_integer:
      return mix_u64(acc, static_cast<uint64_t>(num.get_int64()));
    case simdjson::ondemand::number_type::floating_point_number: {
      double d = num.get_double();
      uint64_t bits = 0;
      std::memcpy(&bits, &d, sizeof(bits));
      return mix_u64(acc, bits);
    }
    case simdjson::ondemand::number_type::big_integer: {
      double d = num.as_double();
      uint64_t bits = 0;
      std::memcpy(&bits, &d, sizeof(bits));
      return mix_u64(acc, bits);
    }
  }
  return acc;
}

// Recursive On-Demand traversal that validates every container, key (unescaped),
// string (unescaped), number (parsed), boolean, and null in the document.
simdjson::error_code walk_ondemand_value(simdjson::ondemand::value val,
                                         uint64_t& acc,
                                         uint64_t& nodes,
                                         int depth) {
  if (depth > kMaxWalkDepth) {
    return simdjson::DEPTH_ERROR;
  }
  ++nodes;

  simdjson::ondemand::json_type t{};
  auto err = val.type().get(t);
  if (err) return err;

  switch (t) {
    case simdjson::ondemand::json_type::object: {
      simdjson::ondemand::object obj;
      err = val.get_object().get(obj);
      if (err) return err;
      for (auto field_res : obj) {
        simdjson::ondemand::field field;
        err = std::move(field_res).get(field);
        if (err) return err;
        std::string_view key;
        err = field.unescaped_key().get(key);
        if (err) return err;
        acc = mix_sv(acc, key);
        err = walk_ondemand_value(field.value(), acc, nodes, depth + 1);
        if (err) return err;
      }
      return simdjson::SUCCESS;
    }
    case simdjson::ondemand::json_type::array: {
      simdjson::ondemand::array arr;
      err = val.get_array().get(arr);
      if (err) return err;
      for (auto elem_res : arr) {
        simdjson::ondemand::value elem;
        err = elem_res.get(elem);
        if (err) return err;
        err = walk_ondemand_value(elem, acc, nodes, depth + 1);
        if (err) return err;
      }
      return simdjson::SUCCESS;
    }
    case simdjson::ondemand::json_type::string: {
      std::string_view sv;
      err = val.get_string().get(sv);
      if (err) return err;
      acc = mix_sv(acc, sv);
      return simdjson::SUCCESS;
    }
    case simdjson::ondemand::json_type::number: {
      simdjson::ondemand::number num;
      err = val.get_number().get(num);
      if (err) return err;
      acc = mix_number(acc, num);
      return simdjson::SUCCESS;
    }
    case simdjson::ondemand::json_type::boolean: {
      bool b = false;
      err = val.get_bool().get(b);
      if (err) return err;
      acc = mix_u64(acc, b ? 2ULL : 1ULL);
      return simdjson::SUCCESS;
    }
    case simdjson::ondemand::json_type::null: {
      bool is_n = false;
      err = val.is_null().get(is_n);
      if (err) return err;
      if (!is_n) return simdjson::INCORRECT_TYPE;
      acc = mix_u64(acc, 3ULL);
      return simdjson::SUCCESS;
    }
    default:
      return simdjson::TAPE_ERROR;
  }
}

simdjson::error_code walk_ondemand_doc(simdjson::ondemand::document& doc,
                                       uint64_t& acc,
                                       uint64_t& nodes) {
  ++nodes;
  simdjson::ondemand::json_type t{};
  auto err = doc.type().get(t);
  if (err) return err;

  switch (t) {
    case simdjson::ondemand::json_type::object: {
      simdjson::ondemand::object obj;
      err = doc.get_object().get(obj);
      if (err) return err;
      for (auto field_res : obj) {
        simdjson::ondemand::field field;
        err = std::move(field_res).get(field);
        if (err) return err;
        std::string_view key;
        err = field.unescaped_key().get(key);
        if (err) return err;
        acc = mix_sv(acc, key);
        err = walk_ondemand_value(field.value(), acc, nodes, 1);
        if (err) return err;
      }
      return simdjson::SUCCESS;
    }
    case simdjson::ondemand::json_type::array: {
      simdjson::ondemand::array arr;
      err = doc.get_array().get(arr);
      if (err) return err;
      for (auto elem_res : arr) {
        simdjson::ondemand::value elem;
        err = elem_res.get(elem);
        if (err) return err;
        err = walk_ondemand_value(elem, acc, nodes, 1);
        if (err) return err;
      }
      return simdjson::SUCCESS;
    }
    case simdjson::ondemand::json_type::string: {
      std::string_view sv;
      err = doc.get_string().get(sv);
      if (err) return err;
      acc = mix_sv(acc, sv);
      return simdjson::SUCCESS;
    }
    case simdjson::ondemand::json_type::number: {
      simdjson::ondemand::number num;
      err = doc.get_number().get(num);
      if (err) return err;
      acc = mix_number(acc, num);
      return simdjson::SUCCESS;
    }
    case simdjson::ondemand::json_type::boolean: {
      bool b = false;
      err = doc.get_bool().get(b);
      if (err) return err;
      acc = mix_u64(acc, b ? 2ULL : 1ULL);
      return simdjson::SUCCESS;
    }
    case simdjson::ondemand::json_type::null: {
      bool is_n = false;
      err = doc.is_null().get(is_n);
      if (err) return err;
      if (!is_n) return simdjson::INCORRECT_TYPE;
      acc = mix_u64(acc, 3ULL);
      return simdjson::SUCCESS;
    }
    default:
      return simdjson::TAPE_ERROR;
  }
}

simdjson::error_code materialize_ondemand_value(simdjson::ondemand::value val,
                                                uint64_t& acc) {
  simdjson::ondemand::json_type t{};
  auto err = val.type().get(t);
  if (err) return err;

  switch (t) {
    case simdjson::ondemand::json_type::string: {
      std::string_view sv;
      err = val.get_string().get(sv);
      if (err) return err;
      acc = mix_sv(acc, sv);
      return simdjson::SUCCESS;
    }
    case simdjson::ondemand::json_type::number: {
      simdjson::ondemand::number num;
      err = val.get_number().get(num);
      if (err) return err;
      acc = mix_number(acc, num);
      return simdjson::SUCCESS;
    }
    case simdjson::ondemand::json_type::boolean: {
      bool b = false;
      err = val.get_bool().get(b);
      if (err) return err;
      acc = mix_u64(acc, b ? 2ULL : 1ULL);
      return simdjson::SUCCESS;
    }
    case simdjson::ondemand::json_type::null: {
      bool is_n = false;
      err = val.is_null().get(is_n);
      if (err) return err;
      if (!is_n) return simdjson::INCORRECT_TYPE;
      acc = mix_u64(acc, 3ULL);
      return simdjson::SUCCESS;
    }
    case simdjson::ondemand::json_type::object:
    case simdjson::ondemand::json_type::array: {
      std::string_view raw;
      err = val.raw_json().get(raw);
      if (err) return err;
      acc = mix_sv(acc, raw);
      return simdjson::SUCCESS;
    }
    default:
      return simdjson::TAPE_ERROR;
  }
}

simdjson::error_code materialize_dom_element(simdjson::dom::element elem,
                                             uint64_t& acc) {
  switch (elem.type()) {
    case simdjson::dom::element_type::STRING: {
      std::string_view sv;
      auto err = elem.get_string().get(sv);
      if (err) return err;
      acc = mix_sv(acc, sv);
      return simdjson::SUCCESS;
    }
    case simdjson::dom::element_type::INT64: {
      int64_t v = 0;
      auto err = elem.get_int64().get(v);
      if (err) return err;
      acc = mix_u64(acc, static_cast<uint64_t>(v));
      return simdjson::SUCCESS;
    }
    case simdjson::dom::element_type::UINT64: {
      uint64_t v = 0;
      auto err = elem.get_uint64().get(v);
      if (err) return err;
      acc = mix_u64(acc, v);
      return simdjson::SUCCESS;
    }
    case simdjson::dom::element_type::DOUBLE: {
      double d = 0.0;
      auto err = elem.get_double().get(d);
      if (err) return err;
      uint64_t bits = 0;
      std::memcpy(&bits, &d, sizeof(bits));
      acc = mix_u64(acc, bits);
      return simdjson::SUCCESS;
    }
    case simdjson::dom::element_type::BOOL: {
      bool b = false;
      auto err = elem.get_bool().get(b);
      if (err) return err;
      acc = mix_u64(acc, b ? 2ULL : 1ULL);
      return simdjson::SUCCESS;
    }
    case simdjson::dom::element_type::NULL_VALUE:
      acc = mix_u64(acc, 3ULL);
      return simdjson::SUCCESS;
    case simdjson::dom::element_type::ARRAY:
      acc = mix_u64(acc, 4ULL);
      return simdjson::SUCCESS;
    case simdjson::dom::element_type::OBJECT:
      acc = mix_u64(acc, 5ULL);
      return simdjson::SUCCESS;
    case simdjson::dom::element_type::BIGINT: {
      std::string_view sv;
      auto err = elem.get_bigint().get(sv);
      if (err) return err;
      acc = mix_sv(acc, sv);
      return simdjson::SUCCESS;
    }
  }
  return simdjson::TAPE_ERROR;
}

struct ModeStats {
  double total_ms = 0.0;
  double median_ms = 0.0;
  double min_ms = 0.0;
  double max_ms = 0.0;
  double throughput_mb_s = 0.0;
  uint64_t checksum = 0;
  uint64_t node_count = 0;
  bool has_node_count = false;
};

template <typename Fn>
ModeStats run_timed(size_t n_bytes, int warmup, int iters, Fn&& fn, const char* label) {
  uint64_t last_checksum = 0;
  uint64_t last_nodes = 0;
  bool has_nodes = false;

  for (int i = 0; i < warmup; ++i) {
    uint64_t acc = 14695981039346656037ULL;
    uint64_t nodes = 0;
    auto err = fn(acc, nodes, has_nodes);
    if (err) {
      std::cerr << "Error during warmup (" << label << "): " << err << "\n";
      std::exit(2);
    }
    do_not_optimize(acc);
    do_not_optimize(nodes);
  }

  std::vector<double> samples_ms;
  samples_ms.reserve(static_cast<size_t>(iters));
  auto t0_total = std::chrono::steady_clock::now();
  for (int i = 0; i < iters; ++i) {
    uint64_t acc = 14695981039346656037ULL;
    uint64_t nodes = 0;
    auto t0 = std::chrono::steady_clock::now();
    auto err = fn(acc, nodes, has_nodes);
    auto t1 = std::chrono::steady_clock::now();
    if (err) {
      std::cerr << "Error during benchmark (" << label << "): " << err << "\n";
      std::exit(2);
    }
    do_not_optimize(acc);
    do_not_optimize(nodes);
    last_checksum = acc;
    last_nodes = nodes;
    samples_ms.push_back(std::chrono::duration<double, std::milli>(t1 - t0).count());
  }
  auto t1_total = std::chrono::steady_clock::now();

  std::sort(samples_ms.begin(), samples_ms.end());
  double median_ms = 0.0;
  if (!samples_ms.empty()) {
    size_t mid = samples_ms.size() / 2;
    if (samples_ms.size() % 2 == 1) {
      median_ms = samples_ms[mid];
    } else {
      median_ms = 0.5 * (samples_ms[mid - 1] + samples_ms[mid]);
    }
  }

  ModeStats st;
  st.total_ms = std::chrono::duration<double, std::milli>(t1_total - t0_total).count();
  st.median_ms = median_ms;
  st.min_ms = samples_ms.empty() ? 0.0 : samples_ms.front();
  st.max_ms = samples_ms.empty() ? 0.0 : samples_ms.back();
  st.throughput_mb_s = (median_ms > 0.0) ? ((static_cast<double>(n_bytes) / 1e6) / (median_ms / 1e3)) : 0.0;
  st.checksum = last_checksum;
  st.node_count = last_nodes;
  st.has_node_count = has_nodes;
  return st;
}

void write_mode_json(std::ostream& os, const char* name, const ModeStats& st, bool trailing_comma) {
  os << "\"" << name << "\":{"
     << std::fixed << std::setprecision(4)
     << "\"total_ms\":" << st.total_ms << ","
     << "\"median_ms\":" << st.median_ms << ","
     << "\"min_ms\":" << st.min_ms << ","
     << "\"max_ms\":" << st.max_ms << ","
     << std::setprecision(2)
     << "\"throughput_mb_s\":" << st.throughput_mb_s << ","
     << "\"checksum\":" << st.checksum;
  if (st.has_node_count) {
    os << ",\"node_count\":" << st.node_count;
  }
  os << "}";
  if (trailing_comma) {
    os << ",";
  }
}

void print_usage(const char* prog) {
  std::cerr << "Usage: " << prog << " <file> --pointer <rfc6901> --warmup N --iters N\n";
}

}  // namespace

int main(int argc, char** argv) {
  std::string file_path;
  std::string pointer;
  int warmup = 5;
  int iters = 50;

  for (int i = 1; i < argc; ++i) {
    std::string arg = argv[i];
    if (arg == "--pointer" && i + 1 < argc) {
      pointer = argv[++i];
    } else if (arg == "--warmup" && i + 1 < argc) {
      warmup = std::atoi(argv[++i]);
    } else if (arg == "--iters" && i + 1 < argc) {
      iters = std::atoi(argv[++i]);
    } else if (arg == "--help" || arg == "-h") {
      print_usage(argv[0]);
      return 0;
    } else if (!arg.empty() && arg[0] != '-' && file_path.empty()) {
      file_path = arg;
    } else {
      std::cerr << "Unknown or incomplete argument: " << arg << "\n";
      print_usage(argv[0]);
      return 2;
    }
  }

  if (file_path.empty() || warmup < 0 || iters <= 0) {
    print_usage(argv[0]);
    return 2;
  }

  simdjson::padded_string padded;
  auto load_err = simdjson::padded_string::load(file_path).get(padded);
  if (load_err) {
    std::cerr << "Failed to load file '" << file_path << "': " << load_err << "\n";
    return 2;
  }
  const size_t n_bytes = padded.size();

  const simdjson::implementation* impl = simdjson::get_active_implementation();
  const std::string impl_name = impl ? impl->name() : "unknown";
  const std::string impl_desc = impl ? impl->description() : "unknown";

  simdjson::ondemand::parser od_parser;
  simdjson::dom::parser dom_parser;

  // Pre-allocate parser capacity once outside the timed loops.
  if (auto err = od_parser.allocate(n_bytes); err) {
    std::cerr << "Failed to allocate ondemand parser: " << err << "\n";
    return 2;
  }
  if (auto err = dom_parser.allocate(n_bytes); err) {
    std::cerr << "Failed to allocate dom parser: " << err << "\n";
    return 2;
  }

  ModeStats od_validate = run_timed(
      n_bytes, warmup, iters,
      [&](uint64_t& acc, uint64_t& nodes, bool& has_nodes) -> simdjson::error_code {
        has_nodes = true;
        simdjson::ondemand::document doc;
        auto err = od_parser.iterate(padded).get(doc);
        if (err) return err;
        return walk_ondemand_doc(doc, acc, nodes);
      },
      "ondemand_validate");

  ModeStats od_get = run_timed(
      n_bytes, warmup, iters,
      [&](uint64_t& acc, uint64_t&, bool&) -> simdjson::error_code {
        simdjson::ondemand::document doc;
        auto err = od_parser.iterate(padded).get(doc);
        if (err) return err;
        simdjson::ondemand::value val;
        err = doc.at_pointer(pointer).get(val);
        if (err) return err;
        return materialize_ondemand_value(val, acc);
      },
      "ondemand_get");

  ModeStats dom_parse = run_timed(
      n_bytes, warmup, iters,
      [&](uint64_t& acc, uint64_t&, bool&) -> simdjson::error_code {
        simdjson::dom::element elem;
        auto err = dom_parser.parse(padded).get(elem);
        if (err) return err;
        acc = mix_u64(acc, static_cast<uint64_t>(elem.type()));
        return simdjson::SUCCESS;
      },
      "dom_parse");

  ModeStats dom_get = run_timed(
      n_bytes, warmup, iters,
      [&](uint64_t& acc, uint64_t&, bool&) -> simdjson::error_code {
        simdjson::dom::element elem;
        auto err = dom_parser.parse(padded).get(elem);
        if (err) return err;
        simdjson::dom::element target;
        err = elem.at_pointer(pointer).get(target);
        if (err) return err;
        return materialize_dom_element(target, acc);
      },
      "dom_get");

  std::cout << "{"
            << "\"bytes\":" << n_bytes << ","
            << "\"version\":\"" << json_escape(SIMDJSON_VERSION) << "\","
            << "\"implementation\":\"" << json_escape(impl_name) << "\","
            << "\"implementation_description\":\"" << json_escape(impl_desc) << "\","
            << "\"pointer\":\"" << json_escape(pointer) << "\","
            << "\"warmup\":" << warmup << ","
            << "\"iters\":" << iters << ","
            << "\"ondemand_validate_scope\":\"stage1+recursive_walk(unescaped_key,get_string,get_number,get_bool,is_null)\","
            << "\"results\":{";
  write_mode_json(std::cout, "ondemand_validate", od_validate, true);
  write_mode_json(std::cout, "ondemand_get", od_get, true);
  write_mode_json(std::cout, "dom_parse", dom_parse, true);
  write_mode_json(std::cout, "dom_get", dom_get, false);
  std::cout << "}}\n";
  return 0;
}
