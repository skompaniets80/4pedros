// Test doubles for the small API surface used by BloodMoonSpawnPatch.
// These are not game or Harmony assemblies; production still compiles against the game SDK.
using System;
using System.Collections.Generic;
using System.Reflection;
using UnityEngine;

internal sealed class ConnectionManager
{
    internal static ConnectionManager Instance;
    internal bool IsServer;
}

internal sealed class World { }
internal sealed class EntityPlayer { }

internal sealed class AIDirectorBloodMoonParty
{
    private bool SpawnZombie(World world, EntityPlayer player, Vector3 _focusPos, Vector3 _radiusV) => true;
    private bool CalcSpawnPos(World world, Vector3 focus, Vector3 radius, ref Vector3 result) => true;
}

namespace UnityEngine
{
    internal struct Vector3
    {
        internal float x, y, z;
        internal Vector3(float x, float y, float z) => (this.x, this.y, this.z) = (x, y, z);
    }

    internal static class Debug
    {
        internal static readonly List<string> Messages = new List<string>();
        internal static void Log(string value) => Messages.Add(value);
        internal static void LogWarning(string value) => Messages.Add(value);
        internal static void LogError(string value) => Messages.Add(value);
    }
}

namespace HarmonyLib
{
    internal static class AccessTools
    {
        internal static Type TypeByName(string name) =>
            name == nameof(AIDirectorBloodMoonParty) ? typeof(AIDirectorBloodMoonParty) : null;

        internal static MethodInfo DeclaredMethod(Type type, string name, Type[] parameters = null)
        {
            const BindingFlags flags = BindingFlags.Public | BindingFlags.NonPublic |
                BindingFlags.Instance | BindingFlags.Static | BindingFlags.DeclaredOnly;
            return parameters == null ? type.GetMethod(name, flags) :
                type.GetMethod(name, flags, null, parameters, null);
        }
    }

    internal sealed class HarmonyMethod
    {
        internal readonly MethodInfo Method;
        internal HarmonyMethod(MethodInfo method) => Method = method;
    }

    internal sealed class Harmony
    {
        internal static MethodInfo Prefix, Postfix, Target;
        internal Harmony(string id) { }
        internal void Patch(MethodInfo original, HarmonyMethod prefix, HarmonyMethod postfix)
        {
            Target = original;
            Prefix = prefix.Method;
            Postfix = postfix.Method;
        }
    }
}
