using System;
using FourPedros;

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

static void Assert(bool condition, string message)
{
    if (!condition)
        throw new Exception(message);
}
