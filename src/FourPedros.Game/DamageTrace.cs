using System;
using System.Reflection;
using System.Threading;
using HarmonyLib;
using UnityEngine;

namespace FourPedros
{
    // Read-only diagnostics. No patch changes arguments, damage, or health.
    internal static class DamageTrace
    {
        private const int MaxCalls = 1000;
        private static int sequence;

        internal static void Install()
        {
            var harmony = new Harmony("fourpedros.damagetrace");
            var damageArgs = new Type[]
            {
                typeof(DamageSource), typeof(int), typeof(bool), typeof(float)
            };
            var responseArgs = new Type[] { typeof(DamageResponse) };

            int installed = 0;
            if (TryPatch(harmony, "DamageEntity", damageArgs)) installed++;
            if (TryPatch(harmony, "damageEntityLocal", damageArgs)) installed++;
            if (TryPatch(harmony, "ProcessDamageResponse", responseArgs)) installed++;
            if (TryPatch(harmony, "ProcessDamageResponseLocal", responseArgs)) installed++;

            Debug.Log($"[4Pedros] Damage Trace 0.1.2 initialized: {installed}/4 methods patched.");
        }

        private static bool TryPatch(Harmony harmony, string methodName, Type[] args)
        {
            try
            {
                var original = AccessTools.DeclaredMethod(typeof(EntityAlive), methodName, args);
                if (original == null)
                {
                    Debug.LogError($"[4Pedros][DamageTrace] Method not found: {methodName}");
                    return false;
                }

                harmony.Patch(
                    original,
                    prefix: new HarmonyMethod(AccessTools.DeclaredMethod(
                        typeof(DamageTrace), nameof(Before))),
                    postfix: new HarmonyMethod(AccessTools.DeclaredMethod(
                        typeof(DamageTrace), nameof(After))));
                Debug.Log($"[4Pedros][DamageTrace] Patched {methodName}");
                return true;
            }
            catch (Exception ex)
            {
                Debug.LogError($"[4Pedros][DamageTrace] Patch {methodName} failed: {ex}");
                return false;
            }
        }

        private static void Before(
            EntityAlive __instance, MethodBase __originalMethod,
            object[] __args, out int __state)
        {
            __state = 0;
            if (!(__instance is EntityZombie) || Volatile.Read(ref sequence) > MaxCalls)
                return;

            int id = Interlocked.Increment(ref sequence);
            if (id > MaxCalls)
            {
                if (id == MaxCalls + 1)
                    Debug.Log($"[4Pedros][DamageTrace] Limit of {MaxCalls} calls reached.");
                return;
            }

            try
            {
                string details = "";
                if (__args != null && __args.Length >= 2 && __args[0] is DamageSource source)
                {
                    details = $" source={source.GetType().Name} strength={__args[1]}";
                }

                Debug.Log($"[4Pedros][DamageTrace] #{id} BEFORE " +
                          $"{__originalMethod.Name} {Describe(__instance)}{details}");
                __state = id;
            }
            catch (Exception ex)
            {
                Debug.LogWarning($"[4Pedros][DamageTrace] Prefix logging failed: {ex.Message}");
            }
        }

        private static void After(
            EntityAlive __instance, MethodBase __originalMethod, int __state)
        {
            if (__state == 0)
                return;

            try
            {
                Debug.Log($"[4Pedros][DamageTrace] #{__state} AFTER " +
                          $"{__originalMethod.Name} {Describe(__instance)}");
            }
            catch (Exception ex)
            {
                Debug.LogWarning($"[4Pedros][DamageTrace] Postfix logging failed: {ex.Message}");
            }
        }

        private static string Describe(EntityAlive entity)
        {
            try
            {
                var id = AccessTools.Field(entity.GetType(), "entityId")?.GetValue(entity);
                var hp = AccessTools.Property(entity.GetType(), "Health")?.GetValue(entity, null);

                return $"type={entity.GetType().Name} id={id ?? "?"} hp={hp ?? "?"}";
            }
            catch
            {
                return $"type={entity.GetType().Name} id=? hp=?";
            }
        }
    }
}
