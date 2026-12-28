using System;

namespace FourPedros
{
    // Each Blood Moon party has an independent cycle. Advance on attempts,
    // including failed positions, so an obstructed quadrant cannot stall it.
    internal sealed class BloodMoonSectorCycle
    {
        private static readonly int[] Order = { 0, 2, 1, 3 };
        private static readonly string[] Labels = { "N (+Z)", "E (+X)", "S (-Z)", "W (-X)" };
        private int next;
        private int succeeded;

        internal int TakeNext()
        {
            lock (this)
            {
                int sector = Order[next];
                next = (next + 1) % Order.Length;
                return sector;
            }
        }

        internal bool MarkFirstSuccess(int sector)
        {
            lock (this)
            {
                int bit = 1 << sector;
                if ((succeeded & bit) != 0)
                    return false;
                succeeded |= bit;
                return true;
            }
        }

        internal static bool TryGetRadius(float x, float z, out float distance)
        {
            distance = (float)Math.Sqrt((double)x * x + (double)z * z);
            return distance > 0f && !float.IsInfinity(distance);
        }

        internal static void GetDirection(int sector, float distance, out float x, out float z)
        {
            x = 0f;
            z = 0f;
            switch (sector)
            {
                case 0: z = distance; break;  // +Z
                case 1: x = distance; break;  // +X
                case 2: z = -distance; break; // -Z
                case 3: x = -distance; break; // -X
                default: throw new ArgumentOutOfRangeException(nameof(sector));
            }
        }

        internal static string Label(int sector) => Labels[sector];
    }
}
