using System;
using System.Runtime.CompilerServices;
using HarmonyLib;
using UnityEngine;

namespace FourPedros
{
    // World-host-only. Keep the original zombie creation and spawn-position
    // search; change just the radius vector passed to the Blood Moon spawner.
    internal static class BloodMoonSpawnPatch
    {
        private const string HarmonyId = "fourpedros.bloodmoon.all-directions";
        private static readonly ConditionalWeakTable<object, BloodMoonSectorCycle> Parties =
            new ConditionalWeakTable<object, BloodMoonSectorCycle>();

        internal static void Install()
        {
            try
            {
                var partyType = AccessTools.TypeByName("AIDirectorBloodMoonParty");
                var spawn = partyType == null ? null : AccessTools.DeclaredMethod(
                    partyType, "SpawnZombie",
                    new[] { typeof(World), typeof(EntityPlayer), typeof(Vector3), typeof(Vector3) });
                // Validate the related native position selector, too. Fail closed if
                // the known spawn pipeline changes in a future game update.
                var position = partyType == null ? null : AccessTools.DeclaredMethod(
                    partyType, "CalcSpawnPos",
                    new[] { typeof(World), typeof(Vector3), typeof(Vector3), typeof(Vector3).MakeByRefType() });
                if (spawn == null || spawn.IsStatic || spawn.ReturnType != typeof(bool) ||
                    position == null || position.IsStatic || position.ReturnType != typeof(bool))
                {
                    Debug.LogWarning("[4Pedros/BloodMoon] Unsupported spawn signatures; using vanilla spawning.");
                    return;
                }

                var parameters = spawn.GetParameters();
                if (parameters[2].Name != "_focusPos" || parameters[3].Name != "_radiusV")
                {
                    Debug.LogWarning("[4Pedros/BloodMoon] Unexpected spawn parameter names; using vanilla spawning.");
                    return;
                }

                var prefix = AccessTools.DeclaredMethod(typeof(BloodMoonSpawnPatch), nameof(BeforeSpawn));
                var postfix = AccessTools.DeclaredMethod(typeof(BloodMoonSpawnPatch), nameof(AfterSpawn));
                new Harmony(HarmonyId).Patch(spawn, prefix: new HarmonyMethod(prefix),
                    postfix: new HarmonyMethod(postfix));
                Debug.Log("[4Pedros/BloodMoon] 360-degree spawning patch installed (N, S, E, W; active on world host only).");
            }
            catch (Exception ex)
            {
                Debug.LogError("[4Pedros/BloodMoon] Patch installation failed; inspect before use: " + ex);
            }
        }

        // Harmony's indexed binding refers to the fourth original argument.
        // Leave the native focus position, vertical offset and radius intact.
        private static void BeforeSpawn(object __instance, ref Vector3 __3, out int __state)
        {
            __state = -1;
            // Do not decide the role at mod initialization: a game process can
            // open a local world, host multiplayer, or join a remote server.
            // IsServer describes the authority over the active world, not the
            // executable type. An unavailable connection manager is not authority.
            var connection = ConnectionManager.Instance;
            if (connection == null || !connection.IsServer)
                return;

            var radius = __3;
            if (!BloodMoonSectorCycle.TryGetRadius(radius.x, radius.z, out float distance))
                return;

            var cycle = Parties.GetValue(__instance, _ => new BloodMoonSectorCycle());
            int sector = cycle.TakeNext();
            BloodMoonSectorCycle.GetDirection(sector, distance, out float x, out float z);
            __3 = new Vector3(x, radius.y, z);
            __state = sector;
        }

        private static void AfterSpawn(object __instance, bool __result, int __state)
        {
            if (!__result || __state < 0 ||
                !Parties.TryGetValue(__instance, out var cycle) ||
                !cycle.MarkFirstSuccess(__state))
                return;

            Debug.Log("[4Pedros/BloodMoon] First successful spawn attempt directed to " +
                BloodMoonSectorCycle.Label(__state) + " for this party.");
        }
    }
}
