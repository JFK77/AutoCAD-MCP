using System.Text.Json;
using Autodesk.AutoCAD.DatabaseServices;
using Autodesk.AutoCAD.Geometry;
using AcException = Autodesk.AutoCAD.Runtime.Exception;

namespace AutoCADBridge;

internal static class ReferenceDrawing
{
    private static double[] Point(Point3d p) => new[] { p.X, p.Y, p.Z };

    internal static string Extract(string path)
    {
        using var database = new Database(false, true);
        database.ReadDwgFile(path, FileOpenMode.OpenForReadAndAllShare, true, null);
        database.CloseInput(true);
        using var transaction = database.TransactionManager.StartTransaction();
        var table = (BlockTable)transaction.GetObject(database.BlockTableId, OpenMode.ForRead);
        var space = (BlockTableRecord)transaction.GetObject(table[BlockTableRecord.ModelSpace], OpenMode.ForRead);
        var entities = new List<Dictionary<string, object?>>();
        var total = 0;
        foreach (ObjectId id in space) {
            total++;
            if (entities.Count >= 500) continue;
            var entity = (Entity)transaction.GetObject(id, OpenMode.ForRead);
            var item = new Dictionary<string, object?> {
                ["type"] = entity.GetRXClass().Name,
                ["handle"] = entity.Handle.ToString(),
                ["layer"] = entity.Layer
            };
            try {
                var bounds = entity.GeometricExtents;
                item["bounds"] = new { min = Point(bounds.MinPoint), max = Point(bounds.MaxPoint) };
            }
            catch (AcException ex) { item["bounds_error"] = ex.ErrorStatus.ToString(); }
            switch (entity) {
                case Line line:
                    item["start"] = Point(line.StartPoint);
                    item["end"] = Point(line.EndPoint);
                    break;
                case Circle circle:
                    item["center"] = Point(circle.Center);
                    item["radius"] = circle.Radius;
                    break;
                case Arc arc:
                    item["center"] = Point(arc.Center);
                    item["radius"] = arc.Radius;
                    item["start_angle_radians"] = arc.StartAngle;
                    item["end_angle_radians"] = arc.EndAngle;
                    break;
                case BlockReference block:
                    item["position"] = Point(block.Position);
                    item["name"] = block.Name;
                    break;
                case DBText text:
                    item["text"] = text.TextString;
                    item["position"] = Point(text.Position);
                    break;
                case MText text:
                    item["text"] = text.Contents;
                    item["position"] = Point(text.Location);
                    break;
            }
            entities.Add(item);
        }
        return JsonSerializer.Serialize(new {
            units = database.Insunits.ToString(), total_entity_count = total,
            returned_count = entities.Count, truncated = total > entities.Count,
            note = "Model-space summary only; block contents and complete geometry are not extracted.",
            entities
        });
    }
}
