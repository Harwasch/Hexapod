#pragma once
#include "Chain.hpp"

namespace vision {
// A coarse retrieval result is never a pose. Give every archived
// place (including reflected views) a vote without a position prior.
// No pointers into the changing map survive the current exposure.
struct PlaceSearch {
  struct Candidate {
    const Image *image;
    const Matches *points;
    const Features *features;
    Pose key;
    bool fixed;
    double floor, uncertainty;
    double score = 0;
    int dx = 0, dy = 0;
    double scale = 1;
  };
  Pose proposal{};
  double stamp = -1e10;
  unsigned cursor = 0;
  bool surveyed = false, ambiguous = false;
  double inherited = 0, uncertainty = 0;

  static bool distinct(Pose a, Pose b) {
    return norm(a.p - b.p) > .15 || norm((a.q.inverse() * b.q).v) > .08;
  }

  // Shortlist on normalized spatial appearance. The mirrored query
  // competes for every place, including behind the last known heading.
  Fit find(Chain &chain, const std::vector<Reference> &spin, const Image &frame, double now) {
    std::vector<Candidate> places;
    auto rank = [&](const Thumbnail &view, Candidate c) {
      if (!view.valid)
        return;
      auto similarity = view.compare(warps, c.dx, c.dy, c.scale);
      rival = std::max(rival, similarity.second);
      c.score = similarity.first;
      if (c.score > .52)
        places.push_back(c);
      chain.audit.place++;
    };
    warps = Thumbnail(frame).variants();
    rival = 0;
    ambiguous = false;
    if (warps.empty())
      return {};
    for (const auto &key : spin)
      if (key.points.size() >= 32 && key.bound <= .05)
        rank(key.small,
             {&key.image, nullptr, &key.points, key.pose, true, key.bound / 3, key.uncertainty});
    auto atlas = [&](const std::deque<Link> &keys, bool control) {
      for (const auto &key : keys) {
        const auto &v = key.view;
        if (v.points.size() >= 32 && now - v.time > .5)
          rank(key.small,
               {&v.image, &v.points, nullptr, v.pose, control, std::sqrt(key.variance), 0});
      }
    };
    atlas(chain.controls, true);
    atlas(chain.map, false);
    chain.audit.ranked = int(places.size());
    if (places.empty())
      return {};
    std::stable_sort(places.begin(), places.end(),
                     [](const Candidate &a, const Candidate &b) { return a.score > b.score; });
    double top = places.front().score;
    // Refuse another plausible place rather than choose by iteration
    // order. Consecutive keys at this place can have different scales.
    if (rival > top - .04) {
      chain.audit.ambiguous = 1;
      ambiguous = true;
      return {};
    }
    for (const auto &other : places)
      if (other.score >= top - .035 && distinct(places.front().key, other.key)) {
        chain.audit.ambiguous = 1;
        ambiguous = true;
        return {};
      }
    int count = 0;
    for (const auto &p : places) {
      if (p.score < top - .09 || distinct(p.key, places.front().key))
        break;
      ++count;
    }
    // Try the best on every frame. Rotate the second geometric check
    // among overlapping keys. Never publish a fit from an old image.
    for (int j = 0; j < std::min(2, count); ++j) {
      auto &place = places[j == 0 ? 0 : 1 + (cursor++ % (count - 1))];
      chain.audit.verified++;
      auto fit = verify(place, frame, chain.audit);
      if (!fit.count())
        continue;
      double dt = now - stamp;
      bool consistent = dt > 0 && dt <= .35 && norm(fit.pose.p - proposal.p) < .045 + dt * 1.5 &&
                        norm((fit.pose.q.inverse() * proposal.q).v) < .025 + dt &&
                        surveyed == place.fixed;
      stamp = now;
      proposal = fit.pose;
      surveyed = place.fixed;
      double old = inherited;
      inherited = place.floor;
      uncertainty = place.uncertainty;
      chain.audit.proposal++;
      if (!consistent)
        return {};
      chain.audit.agreement++;
      inherited = std::max(inherited, old);
      stamp = -1e10;
      return fit;
    }
    return {};
  }

private:
  std::vector<Thumbnail::Warp> warps;
  double rival = 0;
  static Fit verify(const Candidate &c, const Image &live, DTAudit &audit) {
    Matches source;
    if (c.points)
      source = *c.points;
    else {
      auto n = std::min<size_t>(240, c.features->size());
      for (size_t i = 0; i < n; ++i) {
        auto &f = (*c.features)[i * c.features->size() / n];
        source.push_back({f.point, f.pixel});
      }
    }
    Pose seed = c.key;
    // Convert low-resolution shift into an angular hint. Magnification
    // predicts axial motion only for search, never for triangulation.
    V angle{double(c.dy) * live.k.h / (Thumbnail::height * live.k.fy),
            -double(c.dx) * live.k.w / (Thumbnail::width * live.k.fx), 0};
    seed.q = seed.q * Rotation{angle * .5, 1};
    if (c.scale != 1) {
      std::vector<double> z;
      for (const auto &p : source)
        z.push_back(c.key.local(p.point).z);
      auto mid = z.begin() + z.size() / 2;
      std::nth_element(z.begin(), mid, z.end());
      seed.p = seed.world({0, 0, *mid * (1 - 1 / c.scale)});
    }
    auto matches = follow(*c.image, c.key, source, live, seed, 12, .85);
    auto fit = consensus(live.k, matches, seed, false);
    audit.coarse = std::max(audit.coarse, fit.count());
    audit.spread = std::max(audit.spread, fit.cells);
    if (fit.count() < 15 || fit.cells < 4 || fit.count() * 2 < int(matches.size()) ||
        norm(fit.pose.p - seed.p) > .15 || norm((fit.pose.q.inverse() * seed.q).v) > .08)
      return {};
    matches = follow(*c.image, c.key, source, live, fit.pose, 4, .85);
    auto fine = consensus(live.k, matches, fit.pose, false);
    audit.fine = std::max(audit.fine, fine.count());
    audit.fineCells = std::max(audit.fineCells, fine.cells);
    if (fine.count() < 32 || fine.cells < 6 || fine.rms > 1.25 ||
        4 * fine.count() < 3 * int(matches.size()) || norm(fine.pose.p - fit.pose.p) > .035 ||
        norm((fine.pose.q.inverse() * fit.pose.q).v) > .01)
      return {};
    return fine;
  }
};
} // namespace vision
