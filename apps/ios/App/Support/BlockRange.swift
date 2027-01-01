import Foundation
#if canImport(FoundationNetworking)
  import FoundationNetworking
#endif

struct BlockRange: Sendable {
  struct Reply: Sendable {
    let status: Int
    let contentRange: String?
    let parts: [Data]
  }
  typealias Fetch = @Sendable (BlockRange) async throws -> Reply

  let request: URLRequest
  let start: Int
  let lengths: [Int]

  init(feed: PlaceFeed, version: Int, start: Int, lengths: [Int]) {
    self.start = start
    self.lengths = lengths
    var request = feed.mesh(version: version)
    request.cachePolicy = .reloadIgnoringLocalCacheData
    request.setValue("bytes=\(start)-\(start + lengths.reduce(0, +) - 1)", forHTTPHeaderField: "Range")
    request.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
    self.request = request
  }

  func redirect(_ next: URLRequest) -> URLRequest {
    var clean = PhoneReads.redirect(next, from: request.url)
    clean.setValue(request.value(forHTTPHeaderField: "Range"), forHTTPHeaderField: "Range")
    clean.setValue("identity", forHTTPHeaderField: "Accept-Encoding")
    return clean
  }

  func expected(status: Int, contentRange: String?) throws -> [Int] {
    let prefix = "bytes \(start)-"
    guard status == 206, let contentRange, contentRange.hasPrefix(prefix) else { throw URLError(.badServerResponse) }
    let fields = contentRange.dropFirst(prefix.count).split(separator: "/", omittingEmptySubsequences: false)
    guard fields.count == 2, fields.allSatisfy({ $0.utf8.allSatisfy { (48...57).contains($0) } }),
      let last = Int(fields[0]), let total = Int(fields[1]), last >= start, last < total
    else { throw URLError(.badServerResponse) }
    if start == 0, lengths == [BlockPack.first], total < BlockPack.first, last == total - 1 { return [total] }
    guard last == start + lengths.reduce(0, +) - 1 else { throw URLError(.badServerResponse) }
    return lengths
  }

  func read(_ fetch: Fetch) async throws -> [Data] {
    try Task.checkCancellation()
    let reply = try await fetch(self)
    try Task.checkCancellation()
    let sizes = try expected(status: reply.status, contentRange: reply.contentRange)
    guard reply.parts.map(\.count) == sizes else { throw URLError(.badServerResponse) }
    return reply.parts
  }

  static func download(_ range: Self) async throws -> Reply {
    let (stream, sink) = AsyncThrowingStream<Reply, any Error>.makeStream()
    let receiver = Receiver(range, sink)
    let configuration = URLSessionConfiguration.ephemeral
    configuration.urlCache = nil
    let session = URLSession(configuration: configuration, delegate: receiver, delegateQueue: nil)
    defer { session.invalidateAndCancel() }
    session.dataTask(with: range.request).resume()
    for try await reply in stream { return reply }
    throw CancellationError()
  }

  // A dedicated session serializes this request's delegate callbacks. Reject whole-file
  // responses at the headers and split siblings as bytes arrive to avoid a second body copy.
  private final class Receiver: NSObject, URLSessionDataDelegate, @unchecked Sendable {
    let range: BlockRange
    let sink: AsyncThrowingStream<Reply, any Error>.Continuation
    var header: String?
    var sizes = [Int]()
    var parts = [Data]()
    var index = 0

    init(_ range: BlockRange, _ sink: AsyncThrowingStream<Reply, any Error>.Continuation) {
      self.range = range
      self.sink = sink
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, willPerformHTTPRedirection response: HTTPURLResponse,
      newRequest request: URLRequest, completionHandler: @escaping @Sendable (URLRequest?) -> Void) {
      completionHandler(range.redirect(request))
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive response: URLResponse,
      completionHandler: @escaping @Sendable (URLSession.ResponseDisposition) -> Void) {
      let http = response as? HTTPURLResponse
      header = http?.value(forHTTPHeaderField: "Content-Range")
      guard let sizes = try? range.expected(status: http?.statusCode ?? 0, contentRange: header),
        response.expectedContentLength < 0 || response.expectedContentLength == sizes.reduce(0, +) else {
        sink.finish(throwing: URLError(.badServerResponse))
        completionHandler(.cancel)
        return
      }
      self.sizes = sizes
      parts = sizes.map { Data(capacity: $0) }
      completionHandler(.allow)
    }

    func urlSession(_ session: URLSession, dataTask: URLSessionDataTask, didReceive data: Data) {
      var rest = data
      while !rest.isEmpty {
        guard index < sizes.count else {
          sink.finish(throwing: URLError(.badServerResponse))
          dataTask.cancel()
          return
        }
        let n = min(sizes[index] - parts[index].count, rest.count)
        parts[index].append(rest.prefix(n))
        rest = rest.dropFirst(n)
        if parts[index].count == sizes[index] { index += 1 }
      }
    }

    func urlSession(_ session: URLSession, task: URLSessionTask, didCompleteWithError error: (any Error)?) {
      defer { parts = [] }
      if let error { sink.finish(throwing: error) }
      else {
        sink.yield(Reply(status: 206, contentRange: header, parts: parts))
        sink.finish()
      }
    }
  }
}
