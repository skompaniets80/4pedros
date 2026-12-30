using System;
using FourPedros;
using HarmonyLib;
using UnityEngine;

var a = new BloodMoonSectorCycle();
var b = new BloodMoonSectorCycle();
int[] expected = { 0, 2, 1, 3 };

for (int i = 0; i < 128; i++)
{
    int sector = a.TakeNext();
    Assert(sector == expected[i % 4], "Each four attempts must cover all quadrants.");
    // Do not report a success for failed positions. It must not stop cycling.
    if (i % 3 == 0)
        a.MarkFirstSuccess(sector);
}
Assert(b.TakeNext() == 0, "Party counters must be independent.");
Assert(b.TakeNext() == 2, "Opposite directions must be attempted first.");
Assert(b.MarkFirstSuccess(2), "First success must be logged.");
Assert(!b.MarkFirstSuccess(2), "Repeat success must not be logged.");
Assert(b.MarkFirstSuccess(1), "Success in another sector must be logged.");
Assert(BloodMoonSectorCycle.TryGetRadius(24f, 32f, out float radius) && radius == 40f,
    "Preserve the horizontal radius.");
Assert(!BloodMoonSectorCycle.TryGetRadius(0f, 0f, out _), "Do not replace a zero radius.");
Assert(!BloodMoonSectorCycle.TryGetRadius(float.NaN, 1f, out _), "Reject NaN.");
Assert(!BloodMoonSectorCycle.TryGetRadius(1f, float.PositiveInfinity, out _), "Reject infinity.");
(float x, float z)[] directions = { (0f, 40f), (40f, 0f), (0f, -40f), (-40f, 0f) };
for (int i = 0; i < 4; i++)
{
    BloodMoonSectorCycle.GetDirection(i, radius, out float x, out float z);
    Assert((x, z) == directions[i], "Incorrect sector direction or radius.");
}
Console.WriteLine("Blood Moon sector cycle tests passed.");

// Exercise the real prefix/postfix with test doubles. The hook must be
// registered even before a world/session exists.
ConnectionManager.Instance = null;
BloodMoonSpawnPatch.Install();
Assert(Harmony.Target?.Name == "SpawnZombie" && Harmony.Prefix != null && Harmony.Postfix != null,
    "The hook must be installed before world authority is known.");
Assert(Debug.Messages.Exists(s => s.Contains("360-degree spawning patch installed")),
    "Patch installation must be logged.");

var party = new AIDirectorBloodMoonParty();
var original = new Vector3(24f, 9f, 32f);
var result = Attempt(party, original);
Assert(result.state == -1 && Same(result.vector, original),
    "No connection manager must leave the native spawn unchanged.");
ConnectionManager.Instance = new ConnectionManager { IsServer = false };
result = Attempt(party, original);
Assert(result.state == -1 && Same(result.vector, original),
    "A remote multiplayer client must not alter spawn arguments.");
Assert(Debug.Messages.Count == 1, "Non-authoritative calls must not log directional successes.");

// The same process now hosts a world. No remote call may have consumed a sector.
ConnectionManager.Instance.IsServer = true;
result = Attempt(party, original);
Assert(result.state == 0 && Same(result.vector, new Vector3(0f, 9f, 40f)),
    "The host starts at N and preserves horizontal radius and vertical component.");
Assert(Debug.Messages.Exists(s => s.Contains("N (+Z)")), "Host success must be logged.");

// Switch back to a remote session, then return to hosting; the guard must be
// evaluated on every call rather than once at InitMod.
ConnectionManager.Instance.IsServer = false;
result = Attempt(party, original);
Assert(result.state == -1 && Same(result.vector, original), "Authority must not be cached.");
ConnectionManager.Instance.IsServer = true;
result = Attempt(party, original);
Assert(result.state == 2 && Same(result.vector, new Vector3(0f, 9f, -40f)),
    "Remote calls must not advance the host's sector cycle.");
var newParty = new AIDirectorBloodMoonParty();
result = Attempt(newParty, original);
Assert(result.state == 0, "A new world/party gets its own sector cycle.");
Console.WriteLine("Blood Moon world-host authority tests passed.");

static (Vector3 vector, int state) Attempt(object party, Vector3 radius)
{
    object[] args = { party, radius, -1 };
    Harmony.Prefix.Invoke(null, args);
    int state = (int)args[2];
    Harmony.Postfix.Invoke(null, new object[] { party, true, state });
    return ((Vector3)args[1], state);
}

static bool Same(Vector3 a, Vector3 b) => (a.x, a.y, a.z) == (b.x, b.y, b.z);

static void Assert(bool condition, string message)
{
    if (!condition)
        throw new Exception(message);
}
