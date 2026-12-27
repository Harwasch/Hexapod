using System;
using System.Net.Http;
using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Text.RegularExpressions;
using System.Threading.Tasks;

// No URL input, custom URI handler, browser command line or redirects.
internal static class Bridge {
    internal const string Endpoint = "https://twin-api.fly.dev/api/v1/tapo/exchange";
    internal static bool Valid(string value, int length) =>
        value != null && value.Length == length && Regex.IsMatch(value, @"\A[A-Za-z0-9_-]+\z");

    record Credential(string Token);

    internal static async Task<string> Pair(string code, string endpoint = Endpoint) {
        if (!Valid(code,32)) throw new ArgumentException();
        using var http = new HttpClient(new HttpClientHandler {AllowAutoRedirect=false, UseCookies=false}) {
            Timeout=TimeSpan.FromSeconds(15)
        };
        http.DefaultRequestHeaders.Authorization=new AuthenticationHeaderValue("Bearer",code);
        using var reply=await http.PostAsync(endpoint,null);
        reply.EnsureSuccessStatusCode();
        string token=(await reply.Content.ReadFromJsonAsync<Credential>())?.Token;
        if (!Valid(token,43)) throw new InvalidOperationException();
        return token;
    }

    internal static bool Awake(string status,long elapsed) =>
        status=="publishing" && elapsed>=0 && elapsed<8000;
}
