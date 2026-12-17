import bpy

class STUDIO_OT_hello(bpy.types.Operator):
    bl_idname = "studio.hello"
    bl_label = "Hello Studio"

    def execute(self, context):
        self.report({'INFO'}, "Version 1 works")
        return {'FINISHED'}

def register():
    bpy.utils.register_class(STUDIO_OT_hello)

def unregister():
    bpy.utils.unregister_class(STUDIO_OT_hello)